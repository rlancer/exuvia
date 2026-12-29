// Injects the first-party cookieless analytics beacon into built static demo
// HTML pages deployed under exuvia.run/demos/* and slop.exuvia.run/**.
//
// Kept in site/tools/ (never in exuvia/view_publish.py) so users who publish
// their own views with `exuvia publish` never receive any analytics script.
//
// Usage: bun tools/inject-analytics.mjs <dir> [dir...]

import { readdir, readFile, writeFile } from "node:fs/promises";
import { join } from "node:path";

export const MARKER = "data-exuvia-analytics";

// Keep this inline snippet free of `assets/` or `data/` strings so
// scripts/publish_demo.py and deploy-site.yml's asset checks stay clean.
export const SNIPPET = `<script ${MARKER}>(()=>{if(location.protocol!=="https:"&&location.protocol!=="http:")return;const dev=()=>{const w=window.innerWidth||0;return w>0&&w<768?"mobile":w>=768&&w<1024?"tablet":"desktop"};const ref=()=>{if(!document.referrer)return"";try{const h=new URL(document.referrer).hostname.toLowerCase().replace(/^www\\./,""),s=location.hostname.toLowerCase().replace(/^www\\./,"");return h&&h!==s?h:""}catch{return""}};const utm=()=>{if(!location.search)return{};const p=new URLSearchParams(location.search),o={};for(const k of["utm_source","utm_medium","utm_campaign"]){const v=(p.get(k)||"").trim();if(v)o[k]=v.slice(0,64)}return o};const send=(e,t)=>{const d={event:e,path:location.pathname||"/",device:dev()};if(t)d.target=t.slice(0,256);if(e==="pageview"){const r=ref();if(r)d.ref_host=r;Object.assign(d,utm())}const b=JSON.stringify(d);try{if(navigator.sendBeacon&&navigator.sendBeacon("/api/e",new Blob([b],{type:"application/json"})))return}catch{}try{fetch("/api/e",{method:"POST",body:b,headers:{"Content-Type":"application/json"},keepalive:true,credentials:"omit"}).catch(()=>{})}catch{}};const pv=()=>send("pageview");if(document.visibilityState==="prerender")document.addEventListener("visibilitychange",pv,{once:true});else pv();const onLink=ev=>{if(ev.type==="click"&&ev.button!==0)return;if(ev.type==="auxclick"&&ev.button!==1)return;const a=ev.target&&ev.target.closest?ev.target.closest("a[href]"):null;if(!a)return;let u;try{u=new URL(a.href,location.href)}catch{return}if(u.protocol!=="http:"&&u.protocol!=="https:")return;const s=location.hostname.toLowerCase().replace(/^www\\./,""),h=u.hostname.toLowerCase().replace(/^www\\./,"");if(h===s){if(u.pathname.startsWith("/demos/")){const g=u.pathname.slice(7).replace(/\\/+$/,"");if(g)send("demo",g)}else if(u.pathname.startsWith("/workbench")){send("demo","workbench")}return}send("outbound",h+(u.pathname==="/"?"":u.pathname))};document.addEventListener("click",onLink);document.addEventListener("auxclick",onLink)})();</script>`;

export function injectIntoHtml(html) {
  if (html.includes(MARKER)) return { html, changed: false };
  const closeBody = html.lastIndexOf("</body>");
  if (closeBody !== -1) {
    return { html: `${html.slice(0, closeBody)}${SNIPPET}\n${html.slice(closeBody)}`, changed: true };
  }
  const closeHead = html.lastIndexOf("</head>");
  if (closeHead !== -1) {
    return { html: `${html.slice(0, closeHead)}${SNIPPET}\n${html.slice(closeHead)}`, changed: true };
  }
  return { html: `${html}\n${SNIPPET}\n`, changed: true };
}

export async function injectDirectory(root) {
  let count = 0;
  const walk = async (dir) => {
    const entries = await readdir(dir, { withFileTypes: true });
    for (const entry of entries) {
      const full = join(dir, entry.name);
      if (entry.isDirectory()) {
        await walk(full);
      } else if (entry.isFile() && entry.name.endsWith(".html")) {
        const before = await readFile(full, "utf8");
        const { html, changed } = injectIntoHtml(before);
        if (changed) {
          await writeFile(full, html, "utf8");
          count += 1;
        }
      }
    }
  };
  await walk(root);
  return count;
}

if (import.meta.main) {
  const dirs = process.argv.slice(2);
  if (!dirs.length) {
    console.error("Usage: bun tools/inject-analytics.mjs <dir> [dir...]");
    process.exit(1);
  }
  let total = 0;
  for (const dir of dirs) {
    total += await injectDirectory(dir);
  }
  console.log(`Injected analytics beacon into ${total} HTML file(s).`);
}
