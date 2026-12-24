import { useEffect, useMemo, useState } from "react";
import { Button } from "@astryxdesign/core/Button";
import { Link } from "@astryxdesign/core/Link";
import type { MarkdownComponents } from "@astryxdesign/core/Markdown";
import { Text } from "@astryxdesign/core/Text";
import { TextInput } from "@astryxdesign/core/TextInput";
import { Tooltip } from "@astryxdesign/core/Tooltip";
import { api, type Project, type ProjectDoc } from "./api";
import { docLinkOf, docPathOf, withDocLinks, type DocLink } from "./docLinks";
import { AppDialog } from "./ui/AppDialog";
import { Markdown } from "./ui/Markdown";

// What the app bar, Files, the notebook and the timeline need of the
// documents. Their page, with its editor and history, is DocsPage.tsx,
// fetched when Docs is first opened.

/** Where a document's `[[kind:target]]` link goes in the workbench. */
export interface DocLinkHandlers {
  onOpenNode: (name: string) => void;
  onOpenView: (name: string) => void;
  onOpenDoc: (path: string) => void;
}

/** The documents as read for one snapshot of the project: the app bar, Files, the notebook and the timeline ask for them at once. */
const docsOf = new WeakMap<Project, Promise<ProjectDoc[]>>();

function readDocs(project: Project | null): Promise<ProjectDoc[]> {
  const kept = project && docsOf.get(project);
  if (kept) return kept;
  const read = api.docs().then(
    (r) => r.docs,
    () => [],
  );
  if (project) docsOf.set(project, read);
  return read;
}

/** The project's documents, read again whenever the project changes (a save here, the agent, an editor on disk), once for every user of that snapshot. */
export function useDocs(project: Project | null): ProjectDoc[] | null {
  const [docs, setDocs] = useState<ProjectDoc[] | null>(null);
  useEffect(() => {
    let live = true;
    readDocs(project).then((d) => live && setDocs(d));
    return () => {
      live = false;
    };
  }, [project]);
  return docs;
}

/**
 * A project document rendered: exuvia's Markdown (maths typeset, images not
 * fetched) with each `[[node:…]]`, `[[view:…]]` and `[[doc:…]]` a link that
 * opens what it names. One that names nothing reads as plain text, and says
 * so on hover.
 */
export function DocMarkdown(props: {
  text: string;
  project: Project;
  docs: ProjectDoc[] | null;
  headingLevelStart?: 1 | 2 | 3 | 4 | 5 | 6;
} & DocLinkHandlers) {
  const { project, docs, onOpenNode, onOpenView, onOpenDoc } = props;
  const text = useMemo(() => withDocLinks(props.text), [props.text]);
  const link = useMemo<NonNullable<MarkdownComponents["link"]>>(() => {
    const nodes = new Set(project.nodes.map((n) => n.name));
    const views = new Set((project.views ?? []).map((v) => v.name));
    const paths = docs ? new Set(docs.map((d) => d.path)) : null;
    const where = (l: DocLink): { ok: boolean; open: () => void; what: string } => {
      if (l.kind === "node") return { ok: nodes.has(l.target), open: () => onOpenNode(l.target), what: `node ${l.target}` };
      if (l.kind === "view") return { ok: views.has(l.target), open: () => onOpenView(l.target), what: `view ${l.target}` };
      const path = docPathOf(l.target);
      // Until the list has loaded, a document link is taken at its word.
      return { ok: !!path && (paths === null || paths.has(path)), open: () => path && onOpenDoc(path), what: `document ${l.target}` };
    };
    return function DocLinkOut({ href, children }) {
      const l = docLinkOf(href);
      if (!l)
        return (
          <Link href={href} isExternalLink={/^https?:\/\//i.test(href)}>
            {children}
          </Link>
        );
      const to = where(l);
      if (!to.ok)
        return (
          <Tooltip content={`No ${to.what} in this project`}>
            <Text type="inherit" color="secondary">
              {children}
            </Text>
          </Tooltip>
        );
      return (
        <Link
          href={href}
          tooltip={`Open the ${to.what}`}
          onClick={(e) => {
            e.preventDefault();
            to.open();
          }}
        >
          {children}
        </Link>
      );
    };
  }, [project, docs, onOpenNode, onOpenView, onOpenDoc]);
  return (
    <Markdown headingLevelStart={props.headingLevelStart ?? 1} contentWidth="75ch" components={{ link }} plain={props.text}>
      {text}
    </Markdown>
  );
}

/** New document: a name under docs/ (or README), opened on its page to be written and saved. */
export function NewDocDialog(props: { docs: ProjectDoc[] | null; onClose: () => void; onCreate: (path: string) => void }) {
  const [name, setName] = useState("");
  const path = docPathOf(name);
  const taken = !!path && !!props.docs?.some((d) => d.path === path);
  const hasReadme = !!props.docs?.some((d) => d.path === "README.md");
  const problem = !name.trim() ? null : !path ? "Use letters, digits, - and _, and / for a folder" : taken ? `${path} is already there` : null;
  return (
    <AppDialog
      title="New document"
      subtitle="Markdown kept with the project: a plan, a decision log, notes. Teammates and the agent read it."
      onClose={props.onClose}
      onSubmit={() => path && !taken && props.onCreate(path)}
      footer={(form) => <Button type="submit" form={form} variant="primary" label="Create" isDisabled={!path || taken} />}
    >
      <TextInput
        label="Name"
        placeholder={hasReadme ? "plan" : "plan, or README"}
        value={name}
        onChange={setName}
        description={path && !problem ? `Saved as ${path}` : hasReadme ? "Saved under docs/, e.g. plan or research/notes" : "Saved under docs/; README is the project's README.md"}
        status={problem ? { type: "error", message: problem } : undefined}
        hasAutoFocus
      />
    </AppDialog>
  );
}
