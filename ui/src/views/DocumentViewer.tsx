/**
 * Extensible React `<DocumentViewer />` for versioned source files (#737).
 *
 * Runs inside the sandboxed view iframe runtime (no network access, no active
 * HTML/script/macro execution). Renders safe structured previews extracted by
 * the server and always exposes metadata plus an authorized "Download original"
 * action that preserves the exact original bytes and filename.
 */
import { useEffect, useMemo, useState, type CSSProperties, type ReactNode } from "react";
import type {
  DocumentLocation,
  DocumentRenderer,
  SourceFileAttachmentMeta,
  SourceFileMeta,
  SourceFilePreview,
  SourceFileRef,
} from "./protocol";

export type FileClient = {
  preview: (id: string, attachment?: string) => Promise<{ file?: SourceFileMeta; attachment?: SourceFileAttachmentMeta; preview: SourceFilePreview }>;
  bytes: (id: string, attachment?: string) => Promise<{ bytes: ArrayBuffer; media_type: string }>;
  download: (id: string, attachment?: string) => Promise<void>;
};

const customRenderers: DocumentRenderer[] = [];

/** Register a custom renderer for `<DocumentViewer />`. Checked in reverse
 * registration order (newest first) before built-in renderers. Returns an
 * unregister function. */
export function registerDocumentRenderer(renderer: DocumentRenderer): () => void {
  customRenderers.push(renderer);
  return () => {
    const idx = customRenderers.lastIndexOf(renderer);
    if (idx >= 0) customRenderers.splice(idx, 1);
  };
}

export function resolveFileId(file: SourceFileRef | null | undefined): string | null {
  if (!file) return null;
  if (typeof file === "string") return file.trim() || null;
  if (typeof file === "object") {
    const id = file.id ?? file.$exuvia_file;
    return typeof id === "string" && id.trim() ? id.trim() : null;
  }
  return null;
}

function fmtSize(n: number): string {
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  return `${(n / (1024 * 1024)).toFixed(1)} MB`;
}

function parseCell(ref: string | undefined): { col: number; row: number } | null {
  if (!ref) return null;
  const m = /^([A-Za-z]+)(\d+)$/.exec(ref.trim());
  if (!m) return null;
  let col = 0;
  for (const ch of m[1].toUpperCase()) col = col * 26 + (ch.charCodeAt(0) - 64);
  return { col: col - 1, row: parseInt(m[2], 10) - 1 };
}

function parseRange(range: string | undefined): { r0: number; c0: number; r1: number; c1: number } | null {
  if (!range) return null;
  const parts = range.split(":").map((s) => parseCell(s));
  if (parts.length === 1 && parts[0]) return { r0: parts[0].row, c0: parts[0].col, r1: parts[0].row, c1: parts[0].col };
  if (parts.length === 2 && parts[0] && parts[1]) {
    return {
      r0: Math.min(parts[0].row, parts[1].row),
      c0: Math.min(parts[0].col, parts[1].col),
      r1: Math.max(parts[0].row, parts[1].row),
      c1: Math.max(parts[0].col, parts[1].col),
    };
  }
  return null;
}

function highlightText(text: string, needle: string | undefined): ReactNode {
  const q = needle?.trim();
  if (!q) return text;
  const lower = text.toLowerCase();
  const qLower = q.toLowerCase();
  const out: ReactNode[] = [];
  let pos = 0;
  let k = 0;
  while (pos < text.length) {
    const idx = lower.indexOf(qLower, pos);
    if (idx < 0) {
      out.push(text.slice(pos));
      break;
    }
    if (idx > pos) out.push(text.slice(pos, idx));
    out.push(
      <mark key={k++} style={{ background: "var(--stale)", color: "#111", padding: "0 2px", borderRadius: 2 }}>
        {text.slice(idx, idx + q.length)}
      </mark>,
    );
    pos = idx + q.length;
  }
  return out;
}

const boxStyle: CSSProperties = {
  border: "1px solid var(--line)",
  borderRadius: 8,
  background: "var(--panel)",
  color: "var(--text)",
  overflow: "hidden",
  display: "flex",
  flexDirection: "column",
};

const barStyle: CSSProperties = {
  display: "flex",
  alignItems: "center",
  justifyContent: "space-between",
  gap: 8,
  padding: "8px 12px",
  borderBottom: "1px solid var(--line)",
  background: "var(--panel-2)",
  flexWrap: "wrap",
};

const btnStyle: CSSProperties = {
  background: "var(--panel)",
  color: "var(--text)",
  border: "1px solid var(--line)",
  borderRadius: 5,
  padding: "4px 9px",
  fontSize: 12,
  cursor: "pointer",
};

function ImagePreview({ id, attachment, filename, client }: { id: string; attachment?: string; filename: string; client: FileClient }) {
  const [url, setUrl] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [zoom, setZoom] = useState(1);
  const [pan, setPan] = useState({ x: 0, y: 0 });

  useEffect(() => {
    let live = true;
    let objUrl: string | null = null;
    client.bytes(id, attachment).then(
      ({ bytes, media_type }) => {
        if (!live) return;
        objUrl = URL.createObjectURL(new Blob([bytes], { type: media_type }));
        setUrl(objUrl);
      },
      (e: unknown) => live && setErr(e instanceof Error ? e.message : String(e)),
    );
    return () => {
      live = false;
      if (objUrl) URL.revokeObjectURL(objUrl);
    };
  }, [id, attachment, client]);

  if (err) return <div style={{ padding: 12, color: "var(--failed)" }}>{err}</div>;
  if (!url) return <div style={{ padding: 12, color: "var(--muted)" }}>Loading image…</div>;
  return (
    <div>
      <div style={{ display: "flex", gap: 6, padding: "6px 12px", borderBottom: "1px solid var(--line)", alignItems: "center" }}>
        <button type="button" style={btnStyle} onClick={() => setZoom((z) => Math.max(0.25, +(z - 0.25).toFixed(2)))}>
          −
        </button>
        <span style={{ fontSize: 12, color: "var(--muted)" }}>{Math.round(zoom * 100)}%</span>
        <button type="button" style={btnStyle} onClick={() => setZoom((z) => Math.min(4, +(z + 0.25).toFixed(2)))}>
          +
        </button>
        <button type="button" style={btnStyle} onClick={() => { setZoom(1); setPan({ x: 0, y: 0 }); }}>
          Reset
        </button>
        <button type="button" style={btnStyle} onClick={() => setPan((p) => ({ x: p.x - 40, y: p.y }))}>←</button>
        <button type="button" style={btnStyle} onClick={() => setPan((p) => ({ x: p.x + 40, y: p.y }))}>→</button>
      </div>
      <div style={{ overflow: "auto", maxHeight: 480, padding: 12, textAlign: "center" }}>
        <img
          src={url}
          alt={filename}
          style={{
            maxWidth: "100%",
            transform: `translate(${pan.x}px, ${pan.y}px) scale(${zoom})`,
            transformOrigin: "center top",
          }}
        />
      </div>
    </div>
  );
}

function renderBuiltIn(
  id: string,
  attachment: string | undefined,
  meta: { filename: string; media_type: string; size: number },
  preview: SourceFilePreview,
  location: DocumentLocation | undefined,
  client: FileClient,
  onSelectAttachment: (att: SourceFileAttachmentMeta) => void,
): ReactNode {
  if (preview.kind === "pdf") {
    return <PdfRenderer preview={preview} location={location} />;
  }
  if (preview.kind === "word") {
    return <WordRenderer preview={preview} location={location} />;
  }
  if (preview.kind === "spreadsheet") {
    return <SpreadsheetRenderer preview={preview} location={location} />;
  }
  if (preview.kind === "presentation") {
    return <PresentationRenderer preview={preview} location={location} />;
  }
  if (preview.kind === "email") {
    return <EmailRenderer id={id} preview={preview} client={client} onSelectAttachment={onSelectAttachment} />;
  }
  if (preview.kind === "image") {
    return <ImagePreview id={id} attachment={attachment} filename={meta.filename} client={client} />;
  }
  if (preview.kind === "text") {
    return <TextRenderer preview={preview} location={location} />;
  }
  return (
    <div style={{ padding: 16, color: "var(--muted)" }}>
      <p style={{ margin: "0 0 8px", color: "var(--text)" }}>
        {preview.reason ? `Preview unavailable: ${preview.reason}` : `No inline preview renderer for ${meta.media_type}.`}
      </p>
      <p style={{ margin: "0 0 12px", fontSize: 12 }}>
        Download the original file to inspect its exact bytes ({fmtSize(meta.size)}).
      </p>
      <button type="button" style={btnStyle} onClick={() => void client.download(id, attachment)}>
        Download {meta.filename}
      </button>
    </div>
  );
}

function PdfRenderer({ preview, location }: { preview: Extract<SourceFilePreview, { kind: "pdf" }>; location?: DocumentLocation }) {
  const [page, setPage] = useState(Math.max(1, Math.min(preview.page_count || 1, location?.page ?? 1)));
  const [search, setSearch] = useState(location?.highlight ?? location?.query ?? "");
  useEffect(() => {
    if (location?.page) setPage(Math.max(1, Math.min(preview.page_count || 1, location.page)));
    if (location?.highlight !== undefined) setSearch(location.highlight);
  }, [location?.page, location?.highlight, preview.page_count]);
  const cur = preview.pages[page - 1] ?? preview.pages[0];
  const matches = useMemo(() => {
    const q = search.trim().toLowerCase();
    if (!q) return [];
    return preview.pages.filter((p) => p.text.toLowerCase().includes(q)).map((p) => p.page);
  }, [preview.pages, search]);

  return (
    <div>
      <div style={{ display: "flex", gap: 8, padding: "6px 12px", borderBottom: "1px solid var(--line)", alignItems: "center", flexWrap: "wrap" }}>
        <button type="button" style={btnStyle} disabled={page <= 1} onClick={() => setPage((p) => Math.max(1, p - 1))}>
          Prev
        </button>
        <span style={{ fontSize: 12 }}>
          Page {page} of {preview.page_count}
        </span>
        <button type="button" style={btnStyle} disabled={page >= preview.page_count} onClick={() => setPage((p) => Math.min(preview.page_count, p + 1))}>
          Next
        </button>
        <input
          type="search"
          aria-label="Search PDF"
          placeholder="Search passage…"
          value={search}
          onChange={(e) => setSearch(e.target.value)}
          style={{ ...btnStyle, minWidth: 160 }}
        />
        {matches.length > 0 && (
          <span style={{ fontSize: 12, color: "var(--muted)" }}>
            Matches on pages:{" "}
            {matches.slice(0, 8).map((pg) => (
              <button key={pg} type="button" style={{ ...btnStyle, marginLeft: 4 }} onClick={() => setPage(pg)}>
                p.{pg}
              </button>
            ))}
          </span>
        )}
      </div>
      <div style={{ padding: 14, maxHeight: 460, overflow: "auto", whiteSpace: "pre-wrap", fontFamily: "var(--sans)", lineHeight: 1.55 }}>
        {cur ? highlightText(cur.text || "(No extractable text on this page)", search) : "(Empty PDF)"}
      </div>
    </div>
  );
}

function WordRenderer({ preview, location }: { preview: Extract<SourceFilePreview, { kind: "word" }>; location?: DocumentLocation }) {
  const needle = location?.highlight ?? location?.section ?? location?.query;
  return (
    <div style={{ padding: 14, maxHeight: 480, overflow: "auto" }}>
      {preview.blocks.map((b) => {
        if (b.type === "heading") {
          const size = Math.max(14, 22 - (b.level ?? 1) * 2);
          return (
            <div key={b.id} style={{ fontSize: size, fontWeight: 600, margin: "10px 0 6px" }}>
              {highlightText(b.text ?? "", needle)}
            </div>
          );
        }
        if (b.type === "table" && b.rows) {
          return (
            <table key={b.id} style={{ borderCollapse: "collapse", margin: "8px 0", width: "100%", fontSize: 12 }}>
              <tbody>
                {b.rows.map((r, ri) => (
                  <tr key={ri}>
                    {r.map((c, ci) => (
                      <td key={ci} style={{ border: "1px solid var(--line)", padding: "4px 8px" }}>
                        {highlightText(c, needle)}
                      </td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          );
        }
        return (
          <p key={b.id} style={{ margin: "0 0 8px", lineHeight: 1.5 }}>
            {highlightText(b.text ?? "", needle)}
          </p>
        );
      })}
    </div>
  );
}

function SpreadsheetRenderer({ preview, location }: { preview: Extract<SourceFilePreview, { kind: "spreadsheet" }>; location?: DocumentLocation }) {
  const initialIdx = useMemo(() => {
    if (!location?.sheet) return 0;
    const found = preview.sheets.findIndex((s) => s.name === location.sheet);
    return found >= 0 ? found : 0;
  }, [preview.sheets, location?.sheet]);
  const [sheetIdx, setSheetIdx] = useState(initialIdx);
  useEffect(() => setSheetIdx(initialIdx), [initialIdx]);
  const sheet = preview.sheets[sheetIdx] ?? preview.sheets[0];
  const activeRange = useMemo(() => parseRange(location?.range ?? location?.cell), [location?.range, location?.cell]);

  if (!sheet) return <div style={{ padding: 12, color: "var(--muted)" }}>No sheets found.</div>;
  return (
    <div>
      {preview.sheets.length > 1 && (
        <div style={{ display: "flex", gap: 6, padding: "6px 12px", borderBottom: "1px solid var(--line)", flexWrap: "wrap" }}>
          {preview.sheets.map((s, idx) => (
            <button
              key={s.name}
              type="button"
              style={{
                ...btnStyle,
                borderColor: idx === sheetIdx ? "var(--accent)" : "var(--line)",
                fontWeight: idx === sheetIdx ? 600 : 400,
              }}
              onClick={() => setSheetIdx(idx)}
            >
              {s.name}
            </button>
          ))}
        </div>
      )}
      <div style={{ overflow: "auto", maxHeight: 460 }}>
        <table style={{ borderCollapse: "collapse", fontSize: 12, width: "100%", fontFamily: "var(--mono)" }}>
          <thead>
            <tr>
              <th style={{ border: "1px solid var(--line)", padding: "3px 6px", background: "var(--panel-2)", color: "var(--muted)" }} />
              {sheet.columns.map((col) => (
                <th key={col} style={{ border: "1px solid var(--line)", padding: "3px 8px", background: "var(--panel-2)", color: "var(--muted)" }}>
                  {col}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {sheet.rows.map((row, ri) => (
              <tr key={ri}>
                <td style={{ border: "1px solid var(--line)", padding: "3px 6px", background: "var(--panel-2)", color: "var(--muted)", textAlign: "right" }}>
                  {ri + 1}
                </td>
                {row.map((val, ci) => {
                  const selected =
                    activeRange !== null &&
                    ri >= activeRange.r0 &&
                    ri <= activeRange.r1 &&
                    ci >= activeRange.c0 &&
                    ci <= activeRange.c1;
                  return (
                    <td
                      key={ci}
                      data-cell={`${sheet.columns[ci] ?? ci}${ri + 1}`}
                      data-selected={selected ? "true" : undefined}
                      style={{
                        border: "1px solid var(--line)",
                        padding: "3px 8px",
                        background: selected ? "var(--stale)" : undefined,
                        color: selected ? "#111" : undefined,
                        fontWeight: selected ? 600 : undefined,
                      }}
                    >
                      {val}
                    </td>
                  );
                })}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

function PresentationRenderer({ preview, location }: { preview: Extract<SourceFilePreview, { kind: "presentation" }>; location?: DocumentLocation }) {
  const [slide, setSlide] = useState(Math.max(1, Math.min(preview.slide_count || 1, location?.slide ?? 1)));
  useEffect(() => {
    if (location?.slide) setSlide(Math.max(1, Math.min(preview.slide_count || 1, location.slide)));
  }, [location?.slide, preview.slide_count]);
  const cur = preview.slides[slide - 1] ?? preview.slides[0];
  return (
    <div>
      <div style={{ display: "flex", gap: 8, padding: "6px 12px", borderBottom: "1px solid var(--line)", alignItems: "center" }}>
        <button type="button" style={btnStyle} disabled={slide <= 1} onClick={() => setSlide((s) => Math.max(1, s - 1))}>
          Prev
        </button>
        <span style={{ fontSize: 12 }}>
          Slide {slide} of {preview.slide_count}
        </span>
        <button type="button" style={btnStyle} disabled={slide >= preview.slide_count} onClick={() => setSlide((s) => Math.min(preview.slide_count, s + 1))}>
          Next
        </button>
      </div>
      {cur && (
        <div style={{ padding: 18, minHeight: 180 }}>
          {cur.title && <h3 style={{ margin: "0 0 10px", fontSize: 18 }}>{cur.title}</h3>}
          <ul style={{ margin: 0, paddingLeft: 20 }}>
            {cur.blocks.map((b, i) => (
              <li key={i} style={{ marginBottom: 6 }}>
                {highlightText(b, location?.highlight)}
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  );
}

function EmailRenderer({
  id,
  preview,
  client,
  onSelectAttachment,
}: {
  id: string;
  preview: Extract<SourceFilePreview, { kind: "email" }>;
  client: FileClient;
  onSelectAttachment: (att: SourceFileAttachmentMeta) => void;
}) {
  return (
    <div style={{ padding: 14 }}>
      <div style={{ fontSize: 12, color: "var(--muted)", borderBottom: "1px solid var(--line)", paddingBottom: 8, marginBottom: 10 }}>
        {preview.headers.subject && <div style={{ color: "var(--text)", fontWeight: 600, fontSize: 14, marginBottom: 4 }}>{preview.headers.subject}</div>}
        {preview.headers.from && <div>From: {preview.headers.from}</div>}
        {preview.headers.to && <div>To: {preview.headers.to}</div>}
        {preview.headers.date && <div>Date: {preview.headers.date}</div>}
      </div>
      <div style={{ whiteSpace: "pre-wrap", lineHeight: 1.5, maxHeight: 320, overflow: "auto" }}>{preview.body || "(Empty message body)"}</div>
      {preview.attachments.length > 0 && (
        <div style={{ marginTop: 12, paddingTop: 10, borderTop: "1px solid var(--line)" }}>
          <div style={{ fontSize: 12, fontWeight: 600, marginBottom: 6 }}>Attachments ({preview.attachments.length})</div>
          <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
            {preview.attachments.map((att) => (
              <div key={att.id} style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 8, padding: "4px 8px", border: "1px solid var(--line)", borderRadius: 5 }}>
                <span style={{ fontSize: 12 }}>
                  {att.filename} <span style={{ color: "var(--muted)" }}>({fmtSize(att.size)})</span>
                </span>
                <div style={{ display: "flex", gap: 6 }}>
                  <button type="button" style={btnStyle} onClick={() => onSelectAttachment(att)}>
                    Preview
                  </button>
                  <button type="button" style={btnStyle} onClick={() => void client.download(id, att.id)}>
                    Download
                  </button>
                </div>
              </div>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}

function TextRenderer({ preview, location }: { preview: Extract<SourceFilePreview, { kind: "text" }>; location?: DocumentLocation }) {
  const targetLine = useMemo(() => {
    if (location?.line) return location.line;
    if (location?.section && preview.headings.length) {
      const h = preview.headings.find((x) => x.text.toLowerCase().includes(location.section!.toLowerCase()));
      if (h) return h.line;
    }
    return null;
  }, [location?.line, location?.section, preview.headings]);

  return (
    <div style={{ overflow: "auto", maxHeight: 460, fontFamily: "var(--mono)", fontSize: 12 }}>
      {preview.lines.map((ln, idx) => {
        const lineNum = idx + 1;
        const active = targetLine === lineNum;
        return (
          <div
            key={lineNum}
            data-line={lineNum}
            style={{
              display: "flex",
              gap: 10,
              padding: "1px 10px",
              background: active ? "var(--stale)" : undefined,
              color: active ? "#111" : undefined,
            }}
          >
            <span style={{ minWidth: 32, textAlign: "right", color: active ? "#333" : "var(--faint)", userSelect: "none" }}>{lineNum}</span>
            <span style={{ whiteSpace: "pre-wrap", wordBreak: "break-word" }}>{highlightText(ln, location?.highlight)}</span>
          </div>
        );
      })}
    </div>
  );
}

export function createDocumentViewer(client: FileClient) {
  return function DocumentViewer(props: {
    file: SourceFileRef | null | undefined;
    location?: DocumentLocation;
    className?: string;
    style?: CSSProperties;
  }) {
    const id = resolveFileId(props.file);
    const [activeAtt, setActiveAtt] = useState<SourceFileAttachmentMeta | null>(null);
    const attId = activeAtt?.id ?? props.location?.attachment;
    const [state, setState] = useState<{
      loading: boolean;
      error: string | null;
      meta: { filename: string; media_type: string; size: number; id: string } | null;
      preview: SourceFilePreview | null;
    }>({ loading: Boolean(id), error: null, meta: null, preview: null });

    useEffect(() => {
      setActiveAtt(null);
    }, [id]);

    useEffect(() => {
      if (!id) {
        setState({ loading: false, error: null, meta: null, preview: null });
        return;
      }
      let live = true;
      setState((s) => ({ ...s, loading: true, error: null }));
      client.preview(id, attId).then(
        (res) => {
          if (!live) return;
          const m = res.attachment ?? res.file;
          setState({
            loading: false,
            error: null,
            meta: m ? { id: m.id, filename: m.filename, media_type: m.media_type, size: m.size } : null,
            preview: res.preview,
          });
        },
        (e: unknown) => {
          if (!live) return;
          setState({ loading: false, error: e instanceof Error ? e.message : String(e), meta: null, preview: null });
        },
      );
      return () => {
        live = false;
      };
    }, [id, attId]);

    if (!id) {
      return (
        <div className={props.className} style={{ ...boxStyle, padding: 14, color: "var(--muted)", ...props.style }}>
          Select a source file to inspect.
        </div>
      );
    }

    if (state.loading) {
      return (
        <div className={props.className} style={{ ...boxStyle, padding: 14, color: "var(--muted)", ...props.style }}>
          Loading source file…
        </div>
      );
    }

    if (state.error || !state.preview || !state.meta) {
      return (
        <div className={props.className} role="alert" style={{ ...boxStyle, padding: 14, borderColor: "var(--failed)", ...props.style }}>
          <div style={{ fontWeight: 600, marginBottom: 4 }}>Source file unavailable</div>
          <div style={{ fontSize: 12, color: "var(--muted)" }}>{state.error ?? "This version could not be loaded."}</div>
        </div>
      );
    }

    const custom = [...customRenderers].reverse().find((r) => r.matches(state.meta!, state.preview!));

    return (
      <div className={props.className} style={{ ...boxStyle, ...props.style }}>
        <div style={barStyle}>
          <div style={{ display: "flex", alignItems: "center", gap: 8, minWidth: 0 }}>
            {activeAtt && (
              <button type="button" style={btnStyle} onClick={() => setActiveAtt(null)}>
                ← Back to email
              </button>
            )}
            <strong style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{state.meta.filename}</strong>
            <span style={{ fontSize: 11, color: "var(--muted)" }}>
              {state.meta.media_type} · {fmtSize(state.meta.size)}
            </span>
          </div>
          <button type="button" style={btnStyle} onClick={() => void client.download(id, attId)}>
            Download original
          </button>
        </div>
        {custom
          ? (custom.render({ file: state.meta, preview: state.preview, location: props.location, download: () => client.download(id, attId) }) as ReactNode)
          : renderBuiltIn(id, attId, state.meta, state.preview, props.location, client, (att) => setActiveAtt(att))}
      </div>
    );
  };
}
