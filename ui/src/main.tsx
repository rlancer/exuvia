import { lazy, StrictMode } from "react";
import { createRoot } from "react-dom/client";
import "@fontsource-variable/inter/wght.css";
import "@fontsource-variable/jetbrains-mono/wght.css";
// Astryx: its reset, its components' prebuilt styles, then the exuvia theme
// (built from theme/exuviaTheme.ts by `bun run theme`). The app's own styles
// are StyleX (`stylex.create`), compiled by vite.config.ts.
import "@astryxdesign/core/reset.css";
import "@astryxdesign/core/astryx.css";
import "./theme/exuvia.css";
import "@xyflow/react/dist/style.css";
import { reloadOnStaleChunk } from "./chunks";
import ProjectPage from "./ProjectPage";
import { Root } from "./Root";

// A hub serves this page at / as its home and at /admin as its admin page
// (exuvia/server.py HUB_HOME_META, HUB_ADMIN_META); everywhere else it is a
// project's page: its workbench, or one view as an app (ProjectPage.tsx,
// small, which fetches the one it shows at once). Each is fetched on its
// own, so a page downloads only what it shows.
const hubPage = document.querySelector('meta[name="exuvia-hub"]')?.getAttribute("content");
const Page = hubPage === "home" ? lazy(() => import("./Hub")) : hubPage === "admin" ? lazy(() => import("./AdminPage")) : ProjectPage;

reloadOnStaleChunk();

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <Root>
      <Page />
    </Root>
  </StrictMode>,
);
