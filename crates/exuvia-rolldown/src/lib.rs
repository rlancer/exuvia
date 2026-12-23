use std::borrow::Cow;
use std::collections::{BTreeMap, HashMap, HashSet};
use std::sync::{Arc, Mutex, OnceLock};

use anyhow::anyhow;
use arcstr::ArcStr;
use pyo3::prelude::*;
use rolldown::{
    Bundler, BundlerOptions, CodeSplittingMode, InputItem, IsExternal, OutputExports, OutputFormat,
    Platform, RawMinifyOptions, SourceMapType, TreeshakeOptions,
};
use rolldown_common::{ModuleType, Output, ResolvedExternal};
use rolldown_error::{BatchedBuildDiagnostic, BuildDiagnostic};
use rolldown_plugin::{
    HookLoadArgs, HookLoadOutput, HookLoadReturn, HookResolveIdArgs, HookResolveIdOutput,
    HookResolveIdReturn, HookUsage, Plugin, PluginContext, SharedLoadPluginContext,
};
use rolldown_utils::pattern_filter::StringOrRegex;
use serde::Serialize;

const CODE_EXTS: &[&str] = &[".tsx", ".ts", ".jsx", ".js"];
const RESOLVE_EXTS: &[&str] = &[".tsx", ".ts", ".jsx", ".js", ".json", ".css", ".svg"];
const VIEW_PREFIX: &str = "view:///";
const NPM_PREFIX: &str = "npm://";
const ROLLDOWN_VERSION: &str = "1.5.1";

fn runtime() -> &'static tokio::runtime::Runtime {
    static RT: OnceLock<tokio::runtime::Runtime> = OnceLock::new();
    RT.get_or_init(|| {
        tokio::runtime::Builder::new_multi_thread()
            .worker_threads(2)
            .enable_all()
            .build()
            .expect("failed to build tokio runtime")
    })
}

fn normalize_rel(from_file: &str, spec: &str) -> Option<String> {
    let mut parts: Vec<&str> = Vec::new();
    if let Some(idx) = from_file.rfind('/') {
        for p in from_file[..idx].split('/') {
            if !p.is_empty() && p != "." {
                parts.push(p);
            }
        }
    }
    for p in spec.split('/') {
        match p {
            "" | "." => {}
            ".." => {
                parts.pop()?; // Never allow escaping above the view folder
            }
            other => parts.push(other),
        }
    }
    Some(parts.join("/"))
}

fn resolve_view_file(from_file: &str, spec: &str, files: &HashMap<String, String>) -> Option<String> {
    if !spec.starts_with("./") && !spec.starts_with("../") {
        return None;
    }
    let base = normalize_rel(from_file, spec)?;
    if !base.is_empty() && files.contains_key(&base) {
        return Some(base);
    }
    for ext in RESOLVE_EXTS {
        let cand = format!("{base}{ext}");
        if files.contains_key(&cand) {
            return Some(cand);
        }
    }
    for ext in CODE_EXTS {
        let cand = if base.is_empty() {
            format!("index{ext}")
        } else {
            format!("{base}/index{ext}")
        };
        if files.contains_key(&cand) {
            return Some(cand);
        }
    }
    None
}

fn resolve_npm_path(from_npm: &str, spec: &str) -> String {
    if spec.starts_with('/') {
        return spec.to_string();
    }
    let base_no_q = from_npm.split('?').next().unwrap_or(from_npm);
    let mut parts: Vec<&str> = Vec::new();
    if let Some(idx) = base_no_q.rfind('/') {
        for p in base_no_q[..idx].split('/') {
            if !p.is_empty() && p != "." {
                parts.push(p);
            }
        }
    }
    let (spec_path, spec_query) = match spec.find('?') {
        Some(q) => (&spec[..q], Some(&spec[q..])),
        None => (spec, None),
    };
    for p in spec_path.split('/') {
        match p {
            "" | "." => {}
            ".." => {
                parts.pop();
            }
            other => parts.push(other),
        }
    }
    let mut out = format!("/{}", parts.join("/"));
    if let Some(q) = spec_query {
        out.push_str(q);
    }
    out
}

fn package_of(spec: &str) -> String {
    let mut it = spec.split('/');
    if spec.starts_with('@') {
        match (it.next(), it.next()) {
            (Some(a), Some(b)) => format!("{a}/{b}"),
            _ => spec.to_string(),
        }
    } else {
        it.next().unwrap_or(spec).to_string()
    }
}

fn encode_svg_data_url(svg: &str) -> String {
    let mut out = String::with_capacity(svg.len() + 48);
    out.push_str("data:image/svg+xml;charset=utf-8,");
    for b in svg.bytes() {
        match b {
            b'A'..=b'Z'
            | b'a'..=b'z'
            | b'0'..=b'9'
            | b'-'
            | b'_'
            | b'.'
            | b'!'
            | b'~'
            | b'*'
            | b'\''
            | b'('
            | b')' => {
                out.push(b as char);
            }
            _ => {
                out.push_str(&format!("%{b:02X}"));
            }
        }
    }
    out
}

fn module_type_for(path: &str, is_npm: bool) -> ModuleType {
    let clean = path.split('?').next().unwrap_or(path);
    if clean.ends_with(".json") {
        ModuleType::Json
    } else if is_npm {
        ModuleType::Js
    } else if clean.ends_with(".tsx") {
        ModuleType::Tsx
    } else if clean.ends_with(".ts") {
        ModuleType::Ts
    } else if clean.ends_with(".jsx") {
        ModuleType::Jsx
    } else {
        ModuleType::Js
    }
}

#[derive(Debug, Clone, Serialize)]
struct CssAsset {
    path: String,
    source: String,
}

#[derive(Debug, Clone)]
struct RecordedError {
    file: Option<String>,
    message: String,
}

#[derive(Debug)]
struct ExuviaVirtualPlugin {
    files: HashMap<String, String>,
    builtins: HashSet<String>,
    npm_entries: HashMap<String, String>,
    npm_modules: HashMap<String, String>,
    aliases: HashMap<String, String>,
    asset_urls: HashMap<String, String>,
    collected_css: Arc<Mutex<Vec<CssAsset>>>,
    seen_css: Arc<Mutex<HashSet<String>>>,
    recorded_errors: Arc<Mutex<Vec<RecordedError>>>,
}

impl ExuviaVirtualPlugin {
    fn record_css(&self, path: String, source: String) {
        let mut seen = self.seen_css.lock().unwrap();
        if seen.insert(path.clone()) {
            self.collected_css
                .lock()
                .unwrap()
                .push(CssAsset { path, source });
        }
    }

    fn fail(&self, file: Option<String>, message: String) -> anyhow::Error {
        self.recorded_errors.lock().unwrap().push(RecordedError {
            file,
            message: message.clone(),
        });
        anyhow!(message)
    }
}

impl Plugin for ExuviaVirtualPlugin {
    fn name(&self) -> Cow<'static, str> {
        Cow::Borrowed("exuvia:virtual")
    }

    fn register_hook_usage(&self) -> HookUsage {
        HookUsage::ResolveId | HookUsage::Load
    }

    async fn resolve_id(
        &self,
        _ctx: &PluginContext,
        args: &HookResolveIdArgs<'_>,
    ) -> HookResolveIdReturn {
        let spec = args.specifier;

        // 1. Virtual entry point (view:/// or npm://)
        if let Some(rel) = spec.strip_prefix(VIEW_PREFIX) {
            if self.files.contains_key(rel) {
                return Ok(Some(HookResolveIdOutput {
                    id: ArcStr::from(spec),
                    ..Default::default()
                }));
            }
            return Err(self.fail(Some(rel.to_string()), format!("No file {rel} in this view.")));
        }
        if let Some(npm_id) = spec.strip_prefix(NPM_PREFIX) {
            if self.npm_modules.contains_key(npm_id) {
                return Ok(Some(HookResolveIdOutput {
                    id: ArcStr::from(spec),
                    ..Default::default()
                }));
            }
            return Err(self.fail(None, format!("The npm module {npm_id} was not loaded.")));
        }

        let importer = args.importer.unwrap_or("");
        let importer_view = importer.strip_prefix(VIEW_PREFIX).map(str::to_string);

        // 2. Explicit aliases (used by edge_view / publish-view virtual modules)
        if let Some(target_rel) = self.aliases.get(spec) {
            if self.files.contains_key(target_rel) {
                return Ok(Some(HookResolveIdOutput {
                    id: ArcStr::from(format!("{VIEW_PREFIX}{target_rel}")),
                    ..Default::default()
                }));
            }
            return Err(self.fail(
                importer_view,
                format!("Alias \"{spec}\" points to missing file {target_rel}."),
            ));
        }

        // 3. Builtin runtime packages (or Tier-1 externalized npm packages) stay external
        if self.builtins.contains(spec) {
            return Ok(Some(HookResolveIdOutput {
                id: ArcStr::from(spec),
                external: Some(ResolvedExternal::Bool(true)),
                ..Default::default()
            }));
        }

        // 4. Relative or CDN-absolute imports from inside an esm.sh npm module
        if let Some(npm_from) = importer.strip_prefix(NPM_PREFIX) {
            if spec.starts_with("./") || spec.starts_with("../") || spec.starts_with('/') {
                let target = resolve_npm_path(npm_from, spec);
                if self.npm_modules.contains_key(&target) {
                    return Ok(Some(HookResolveIdOutput {
                        id: ArcStr::from(format!("{NPM_PREFIX}{target}")),
                        ..Default::default()
                    }));
                }
                return Err(self.fail(None, format!("The npm module {target} was not loaded.")));
            }
            // Bare import inside an npm module: check npm_entries before failing
            if let Some(entry_id) = self.npm_entries.get(spec) {
                if self.npm_modules.contains_key(entry_id) {
                    return Ok(Some(HookResolveIdOutput {
                        id: ArcStr::from(format!("{NPM_PREFIX}{entry_id}")),
                        ..Default::default()
                    }));
                }
            }
            return Err(self.fail(
                None,
                format!(
                    "The npm module {npm_from} imports \"{spec}\", which was not loaded: import \"{spec}\" in the view too."
                ),
            ));
        }

        // 5. Relative imports from a view file (strictly confined inside the view folder)
        if spec.starts_with("./") || spec.starts_with("../") {
            let from_rel = importer_view.as_deref().unwrap_or(importer);
            if let Some(resolved) = resolve_view_file(from_rel, spec, &self.files) {
                return Ok(Some(HookResolveIdOutput {
                    id: ArcStr::from(format!("{VIEW_PREFIX}{resolved}")),
                    ..Default::default()
                }));
            }
            let msg = format!("Cannot find \"{spec}\" from {from_rel}.");
            return Err(self.fail(importer_view, msg));
        }

        // 6. Bare imports: npm packages declared for the view
        if let Some(entry_id) = self.npm_entries.get(spec) {
            if self.npm_modules.contains_key(entry_id) {
                return Ok(Some(HookResolveIdOutput {
                    id: ArcStr::from(format!("{NPM_PREFIX}{entry_id}")),
                    ..Default::default()
                }));
            }
        }

        // 7. Never fall back to the OS filesystem — fail cleanly with Exuvia guidance
        let from_rel = importer_view.as_deref().unwrap_or(importer);
        if spec.contains(':') {
            let scheme = spec.split(':').next().unwrap_or("");
            let msg = format!(
                "Cannot import \"{spec}\": a view runs in the browser, which has no {scheme}: modules."
            );
            return Err(self.fail(importer_view, msg));
        }
        let pkg = package_of(spec);
        let mut sorted_builtins: Vec<&str> = self.builtins.iter().map(String::as_str).collect();
        sorted_builtins.sort_unstable();
        if self.builtins.iter().any(|b| package_of(b) == pkg) {
            let msg = format!(
                "Cannot import \"{spec}\": the views runtime has {pkg} but not that part of it; a view can import its own files and: {}.",
                sorted_builtins.join(", ")
            );
            return Err(self.fail(importer_view, msg));
        }
        let msg = format!(
            "Cannot import \"{spec}\" from {from_rel}: {pkg} is not in the project's package.json; without it, a view can import its own files and: {}.",
            sorted_builtins.join(", ")
        );
        Err(self.fail(importer_view, msg))
    }

    async fn load(
        &self,
        _ctx: SharedLoadPluginContext,
        args: &HookLoadArgs<'_>,
    ) -> HookLoadReturn {
        if let Some(rel) = args.id.strip_prefix(VIEW_PREFIX) {
            let source = self
                .files
                .get(rel)
                .ok_or_else(|| self.fail(Some(rel.to_string()), format!("No file {rel} in this view.")))?;

            if rel.ends_with(".css") {
                self.record_css(rel.to_string(), source.clone());
                return Ok(Some(HookLoadOutput {
                    code: ArcStr::from("export {};\n"),
                    module_type: Some(ModuleType::Js),
                    ..Default::default()
                }));
            }

            if let Some(url) = self.asset_urls.get(rel) {
                let js = format!("export default {};\n", serde_json::to_string(url)?);
                return Ok(Some(HookLoadOutput {
                    code: ArcStr::from(js),
                    module_type: Some(ModuleType::Js),
                    ..Default::default()
                }));
            }

            if rel.ends_with(".svg") {
                let data_url = encode_svg_data_url(source);
                let js = format!("export default {};\n", serde_json::to_string(&data_url)?);
                return Ok(Some(HookLoadOutput {
                    code: ArcStr::from(js),
                    module_type: Some(ModuleType::Js),
                    ..Default::default()
                }));
            }

            // Binary / data-URL assets (png, jpg, woff2, etc. as served by Exuvia's read_view)
            if !CODE_EXTS.iter().any(|e| rel.ends_with(e)) && !rel.ends_with(".json") {
                let js = format!("export default {};\n", serde_json::to_string(source)?);
                return Ok(Some(HookLoadOutput {
                    code: ArcStr::from(js),
                    module_type: Some(ModuleType::Js),
                    ..Default::default()
                }));
            }

            return Ok(Some(HookLoadOutput {
                code: ArcStr::from(source.as_str()),
                module_type: Some(module_type_for(rel, false)),
                ..Default::default()
            }));
        }

        if let Some(npm_id) = args.id.strip_prefix(NPM_PREFIX) {
            let source = self
                .npm_modules
                .get(npm_id)
                .ok_or_else(|| self.fail(None, format!("The npm module {npm_id} was not loaded.")))?;
            let clean = npm_id.split('?').next().unwrap_or(npm_id);
            if clean.ends_with(".css") {
                self.record_css(npm_id.to_string(), source.clone());
                return Ok(Some(HookLoadOutput {
                    code: ArcStr::from("export {};\n"),
                    module_type: Some(ModuleType::Js),
                    ..Default::default()
                }));
            }
            return Ok(Some(HookLoadOutput {
                code: ArcStr::from(source.as_str()),
                module_type: Some(module_type_for(npm_id, true)),
                ..Default::default()
            }));
        }

        Ok(None)
    }
}

#[derive(Serialize)]
struct DiagOut {
    kind: String,
    severity: String,
    message: String,
    file: Option<String>,
    line: Option<usize>,
    column: Option<usize>,
}

#[derive(Serialize)]
struct BundleOut {
    ok: bool,
    code: String,
    css: Vec<CssAsset>,
    /// 1-based bundle line -> (view source file, 1-based original line); npm frames omitted.
    line_map: BTreeMap<u32, (String, u32)>,
    sourcemap: Option<String>,
    warnings: Vec<DiagOut>,
    errors: Vec<DiagOut>,
}

fn clean_plugin_message(msg: String) -> String {
    if let Some(idx) = msg.find("Caused by:\n") {
        let rest = msg[idx + "Caused by:\n".len()..].trim();
        if !rest.is_empty() {
            return rest.to_string();
        }
    }
    msg
}

fn clean_view_source(src: &str) -> Option<String> {
    for prefix in ["../view:/", "view:///", "view:/"] {
        if let Some(rest) = src.strip_prefix(prefix) {
            return Some(rest.to_string());
        }
    }
    None
}

fn convert_diags(diags: &[BuildDiagnostic], recorded: &[RecordedError]) -> Vec<DiagOut> {
    diags
        .iter()
        .map(|d| {
            let rendered = d.to_diagnostic();
            let loc = rendered.get_primary_location();
            let message = clean_plugin_message(rendered.convert_to_string(false));
            let mut file = loc.as_ref().map(|(f, ..)| {
                clean_view_source(f).unwrap_or_else(|| f.clone())
            });
            if file.is_none() {
                if let Some(hit) = recorded.iter().find(|r| r.message == message) {
                    file = hit.file.clone();
                }
            }
            DiagOut {
                kind: d.kind().to_string(),
                severity: format!("{:?}", d.severity()).to_lowercase(),
                message,
                file,
                line: loc.as_ref().map(|(_, l, ..)| *l),
                column: loc.as_ref().map(|(_, _, c, _)| *c),
            }
        })
        .collect()
}

#[allow(clippy::too_many_arguments)]
fn run_bundle(
    input_spec: String,
    files: HashMap<String, String>,
    builtins: Vec<String>,
    npm_entries: HashMap<String, String>,
    npm_modules: HashMap<String, String>,
    aliases: HashMap<String, String>,
    asset_urls: HashMap<String, String>,
    format_str: String,
    sourcemap: bool,
    minify: bool,
    define: HashMap<String, String>,
) -> Result<String, String> {
    let format = match format_str.as_str() {
        "cjs" => OutputFormat::Cjs,
        "esm" => OutputFormat::Esm,
        "iife" => OutputFormat::Iife,
        other => return Err(format!("Unsupported format: {other} (expected cjs, esm, or iife)")),
    };

    let external = if builtins.is_empty() {
        None
    } else {
        Some(IsExternal::StringOrRegex(
            builtins
                .iter()
                .map(|b| StringOrRegex::String(b.clone()))
                .collect(),
        ))
    };

    let collected_css = Arc::new(Mutex::new(Vec::<CssAsset>::new()));
    let seen_css = Arc::new(Mutex::new(HashSet::<String>::new()));
    let recorded_errors = Arc::new(Mutex::new(Vec::<RecordedError>::new()));
    let plugin = ExuviaVirtualPlugin {
        files,
        builtins: builtins.into_iter().collect(),
        npm_entries,
        npm_modules,
        aliases,
        asset_urls,
        collected_css: collected_css.clone(),
        seen_css,
        recorded_errors: recorded_errors.clone(),
    };

    let define_opt = if define.is_empty() {
        None
    } else {
        Some(define.into_iter().collect())
    };

    let options = BundlerOptions {
        input: Some(vec![InputItem {
            name: Some("view".to_string()),
            import: input_spec,
        }]),
        platform: Some(Platform::Browser),
        external,
        define: define_opt,
        format: Some(format),
        // Named guarantees `exports.default` is always populated for default-only entries.
        exports: Some(OutputExports::Named),
        code_splitting: Some(CodeSplittingMode::Bool(false)),
        treeshake: TreeshakeOptions::Boolean(true),
        // Hidden builds `chunk.map` in memory without appending `//# sourceMappingURL=...`.
        sourcemap: if sourcemap {
            Some(SourceMapType::Hidden)
        } else {
            None
        },
        minify: Some(RawMinifyOptions::Bool(minify)),
        ..Default::default()
    };

    let bundler_res = Bundler::with_plugins(options, vec![ExuviaVirtualPlugin::new_shared(plugin)]);
    let mut bundler = match bundler_res {
        Ok(b) => b,
        Err(batched) => {
            let rec = recorded_errors.lock().unwrap();
            return Ok(serde_json::to_string(&failure_out(batched, &rec)).unwrap());
        }
    };

    let gen_res = runtime().block_on(bundler.generate());
    let output = match gen_res {
        Ok(out) => out,
        Err(batched) => {
            let rec = recorded_errors.lock().unwrap();
            return Ok(serde_json::to_string(&failure_out(batched, &rec)).unwrap());
        }
    };

    let mut code = String::new();
    let css = collected_css.lock().unwrap().clone();
    let mut sm_json: Option<String> = None;
    let mut line_map: BTreeMap<u32, (String, u32)> = BTreeMap::new();

    for item in output.assets {
        if let Output::Chunk(chunk) = item {
            if chunk.is_entry {
                code = chunk.code.clone();
                if let Some(map) = chunk.map.as_ref() {
                    for token in map.get_tokens() {
                        if let Some(src_id) = token.get_source_id() {
                            if let Some(src_name) = map.get_source(src_id) {
                                if let Some(clean) = clean_view_source(src_name) {
                                    let dst_line = token.get_dst_line() + 1;
                                    let src_line = token.get_src_line() + 1;
                                    line_map.entry(dst_line).or_insert((clean, src_line));
                                }
                            }
                        }
                    }
                    sm_json = Some(map.to_json_string());
                }
            }
        }
    }

    let rec = recorded_errors.lock().unwrap();
    let res = BundleOut {
        ok: true,
        code,
        css,
        line_map,
        sourcemap: sm_json,
        warnings: convert_diags(&output.warnings, &rec),
        errors: Vec::new(),
    };
    serde_json::to_string(&res).map_err(|e| e.to_string())
}

fn failure_out(batched: BatchedBuildDiagnostic, recorded: &[RecordedError]) -> BundleOut {
    BundleOut {
        ok: false,
        code: String::new(),
        css: Vec::new(),
        line_map: BTreeMap::new(),
        sourcemap: None,
        warnings: Vec::new(),
        errors: convert_diags(&batched.into_vec(), recorded),
    }
}

#[pyfunction]
fn version() -> &'static str {
    env!("CARGO_PKG_VERSION")
}

#[pyfunction]
fn rolldown_version() -> &'static str {
    ROLLDOWN_VERSION
}

#[pyfunction]
#[allow(clippy::too_many_arguments)]
#[pyo3(signature = (entry, files, builtins=None, npm_entries=None, npm_modules=None, aliases=None, asset_urls=None, format="cjs", sourcemap=true, minify=false, define=None))]
fn bundle_view_json(
    py: Python<'_>,
    entry: String,
    files: HashMap<String, String>,
    builtins: Option<Vec<String>>,
    npm_entries: Option<HashMap<String, String>>,
    npm_modules: Option<HashMap<String, String>>,
    aliases: Option<HashMap<String, String>>,
    asset_urls: Option<HashMap<String, String>>,
    format: &str,
    sourcemap: bool,
    minify: bool,
    define: Option<HashMap<String, String>>,
) -> PyResult<String> {
    let builtins = builtins.unwrap_or_default();
    let npm_entries = npm_entries.unwrap_or_default();
    let npm_modules = npm_modules.unwrap_or_default();
    let aliases = aliases.unwrap_or_default();
    let asset_urls = asset_urls.unwrap_or_default();
    let format_str = format.to_string();
    let define = define.unwrap_or_default();
    let input_spec = format!("{VIEW_PREFIX}{entry}");

    let out = py.allow_threads(move || {
        run_bundle(
            input_spec,
            files,
            builtins,
            npm_entries,
            npm_modules,
            aliases,
            asset_urls,
            format_str,
            sourcemap,
            minify,
            define,
        )
    });

    out.map_err(pyo3::exceptions::PyRuntimeError::new_err)
}

#[pyfunction]
#[allow(clippy::too_many_arguments)]
#[pyo3(signature = (entry_id, npm_modules, builtins=None, npm_entries=None, format="cjs", minify=false, define=None))]
fn bundle_npm_package_json(
    py: Python<'_>,
    entry_id: String,
    npm_modules: HashMap<String, String>,
    builtins: Option<Vec<String>>,
    npm_entries: Option<HashMap<String, String>>,
    format: &str,
    minify: bool,
    define: Option<HashMap<String, String>>,
) -> PyResult<String> {
    let builtins = builtins.unwrap_or_default();
    let npm_entries = npm_entries.unwrap_or_default();
    let format_str = format.to_string();
    let define = define.unwrap_or_default();
    let input_spec = format!("{NPM_PREFIX}{entry_id}");

    let out = py.allow_threads(move || {
        run_bundle(
            input_spec,
            HashMap::new(),
            builtins,
            npm_entries,
            npm_modules,
            HashMap::new(),
            HashMap::new(),
            format_str,
            false,
            minify,
            define,
        )
    });

    out.map_err(pyo3::exceptions::PyRuntimeError::new_err)
}

#[pymodule]
fn _native(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(version, m)?)?;
    m.add_function(wrap_pyfunction!(rolldown_version, m)?)?;
    m.add_function(wrap_pyfunction!(bundle_view_json, m)?)?;
    m.add_function(wrap_pyfunction!(bundle_npm_package_json, m)?)?;
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn normalize_rel_stays_inside_view() {
        assert_eq!(normalize_rel("App.tsx", "./lib/format"), Some("lib/format".into()));
        assert_eq!(normalize_rel("lib/format.ts", "../style.css"), Some("style.css".into()));
        assert_eq!(normalize_rel("App.tsx", "../escape.ts"), None);
        assert_eq!(normalize_rel("lib/format.ts", "../../escape.ts"), None);
    }

    #[test]
    fn resolve_npm_path_handles_relative_and_query() {
        assert_eq!(
            resolve_npm_path("/recharts@2.15.0/es2022/recharts.mjs", "./chunk.mjs"),
            "/recharts@2.15.0/es2022/chunk.mjs"
        );
        assert_eq!(
            resolve_npm_path("/pkg@1.0.0/sub/a.mjs?target=es2022", "../b.mjs?v=1"),
            "/pkg@1.0.0/b.mjs?v=1"
        );
        assert_eq!(
            resolve_npm_path("/a/b.mjs", "/c@1.0.0/index.mjs"),
            "/c@1.0.0/index.mjs"
        );
    }

    #[test]
    fn clean_view_source_strips_prefixes_and_skips_npm() {
        assert_eq!(clean_view_source("../view:/lib/rate.ts"), Some("lib/rate.ts".into()));
        assert_eq!(clean_view_source("view:///App.tsx"), Some("App.tsx".into()));
        assert_eq!(clean_view_source("../npm:/pkg@1/index.mjs"), None);
    }

    #[test]
    fn svg_data_url_encodes_markup() {
        assert_eq!(
            encode_svg_data_url("<svg/>"),
            "data:image/svg+xml;charset=utf-8,%3Csvg%2F%3E"
        );
    }
}
