import { useEffect, useMemo, useRef } from "react";
import * as stylex from "@stylexjs/stylex";
import { colorVars, radiusVars, shadowVars, spacingVars, typographyVars } from "@astryxdesign/core/theme/tokens.stylex";
import { Heading } from "@astryxdesign/core/Heading";
import { IconButton } from "@astryxdesign/core/IconButton";
import { Text } from "@astryxdesign/core/Text";
import { TreeList, type TreeListItemData } from "@astryxdesign/core/TreeList";
import type { Cell, Section } from "./notebookOrder";
import { IconChevronLeft, IconCollapse, IconDoc, IconLayers, IconUncollapse, IconWindow } from "./icons";
import { StateDot } from "./ui/state";

/** What an entry of the contents stands for: the project's README (in the notebook, over the graph), a stage's section, or one of its cells. */
export type Entry = { kind: "readme"; id: typeof README_ID } | { kind: "section"; id: string; section: Section } | Cell;

/** The id of the README's entry, first in the notebook's contents when it shows the README. */
export const README_ID = "doc:README.md";

/** The README's card in the notebook: whether it is open, and how to fold or unfold it. */
export interface ReadmeFold {
  open: boolean;
  onToggle: (open: boolean) => void;
}

/** The id of a section's entry (a cell's is its own `id`). */
export const sectionId = (s: Section) => `section:${s.key}`;

/**
 * What a stage's sections fold under in the notebook: its name, so a stage
 * split in two parts folds as one. A cell folds under its own `id`.
 */
export const stageFold = (s: Section): string | null => (s.stage ? `stage:${s.stage.name}` : null);

/**
 * What on the page folds: the cells that do (nodes, and pinned views: a view
 * that is not pinned is a line already), the stages, and the stage each cell is in.
 */
export function foldKeys(sections: Section[]): { cellKeys: string[]; stageKeys: string[]; stageOf: Map<string, string> } {
  const cellKeys: string[] = [];
  const stageKeys = new Set<string>();
  const stageOf = new Map<string, string>();
  for (const s of sections) {
    const key = stageFold(s);
    if (key) stageKeys.add(key);
    for (const c of s.cells) {
      if (c.kind === "node" || c.pinned) cellKeys.push(c.id);
      if (key) stageOf.set(c.id, key);
    }
  }
  return { cellKeys, stageKeys: [...stageKeys], stageOf };
}

/** The entries in reading order, as the notebook shows them: the ids a scroll-spy walks. */
export function entryIds(sections: Section[], views = true): string[] {
  return sections.flatMap((s) => [...(s.stage ? [sectionId(s)] : []), ...s.cells.filter((c) => views || c.kind === "node").map((c) => c.id)]);
}

/**
 * The tree's rows: a stage is a branch over its cells, open to start with;
 * cells in no stage sit at the top level where they come.
 */
function rows(
  sections: Section[],
  opts: { views: boolean; readme: ReadmeFold | null; folded: ReadonlySet<string>; current: string | null; onPick: (e: Entry) => void },
): TreeListItemData[] {
  const leaf = (c: Cell): TreeListItemData =>
    c.kind === "node"
      ? {
          id: c.id,
          label: (
            <Text maxLines={1} color={opts.folded.has(c.id) ? "secondary" : undefined} xstyle={styles.mono}>
              {c.node.name}
            </Text>
          ),
          startContent: <StateDot state={c.node.state} />,
          isSelected: opts.current === c.id,
          onClick: () => opts.onPick(c),
        }
      : {
          id: c.id,
          label: (
            <Text maxLines={1} color="secondary">
              {c.view.title || c.view.name}
            </Text>
          ),
          startContent: <IconWindow />,
          isSelected: opts.current === c.id,
          onClick: () => opts.onPick(c),
        };
  const fold = opts.readme;
  const readme: TreeListItemData[] = fold
    ? [
        {
          id: README_ID,
          label: (
            <Text maxLines={1} color={fold.open ? undefined : "secondary"}>
              README
            </Text>
          ),
          startContent: <IconDoc />,
          endContent: (
            <IconButton
              size="sm"
              variant="ghost"
              label={fold.open ? "Hide the README" : "Show the README"}
              tooltip={fold.open ? "Fold the README to its title" : "Show the README"}
              icon={fold.open ? <IconCollapse /> : <IconUncollapse />}
              onClick={(e) => {
                e.stopPropagation();
                fold.onToggle(!fold.open);
              }}
            />
          ),
          isSelected: opts.current === README_ID,
          onClick: () => opts.onPick({ kind: "readme", id: README_ID }),
        },
      ]
    : [];
  return readme.concat(sections.flatMap((s): TreeListItemData[] => {
    const cells = s.cells.filter((c) => opts.views || c.kind === "node").map(leaf);
    if (!s.stage) return cells;
    const id = sectionId(s);
    const nodes = s.cells.filter((c) => c.kind === "node").length;
    return [
      {
        id,
        label: (
          <Text weight="medium" maxLines={1} color={opts.folded.has(stageFold(s)!) ? "secondary" : undefined}>
            {s.stage.title}
            {s.continued ? " (continued)" : ""}
          </Text>
        ),
        startContent: <IconLayers />,
        endContent: (
          <Text type="supporting" color="secondary" hasTabularNumbers>
            {nodes}
          </Text>
        ),
        isSelected: opts.current === id,
        isExpanded: true,
        onClick: () => opts.onPick({ kind: "section", id, section: s }),
        children: cells,
      },
    ];
  }));
}

/**
 * The graph's table of contents: its stages, each foldable, over their nodes
 * (and, in the notebook, the views after them), in the notebook's reading
 * order, under the README where the notebook shows it (`readme`, which can
 * fold or unfold its card from here). Cells and stages folded in the
 * notebook (`folded`) are in the secondary colour. The entry
 * for where you are is marked and kept in view; a click goes there.
 * `floating` draws it as a panel over the canvas, else as a pane.
 */
export function ContentsPanel(props: {
  sections: Section[];
  current: string | null;
  onPick: (e: Entry) => void;
  onClose: () => void;
  views?: boolean;
  /** The README is on the page, over the graph: its entry comes first, with a button to fold its card. */
  readme?: ReadmeFold | null;
  /** What the notebook has folded: cells by `id`, stages by `stageFold`. */
  folded?: ReadonlySet<string>;
  floating?: boolean;
}) {
  const { sections, current, onPick, views = true, readme = null, folded = NONE } = props;
  const items = useMemo(() => rows(sections, { views, readme, folded, current, onPick }), [sections, views, readme, folded, current, onPick]);
  const nodes = useMemo(() => sections.reduce((n, s) => n + s.cells.filter((c) => c.kind === "node").length, 0), [sections]);
  const body = useRef<HTMLDivElement>(null);
  // Keep the marked entry in view as the page under it scrolls.
  useEffect(() => {
    const row = current ? body.current?.querySelector('[aria-selected="true"]') : null;
    row?.scrollIntoView({ block: "nearest" });
  }, [current]);
  return (
    <section aria-label="Contents" {...stylex.props(styles.panel, props.floating ? styles.floating : styles.pane)}>
      <header {...stylex.props(styles.head)}>
        <Heading level={5} accessibilityLevel={2}>
          Contents
        </Heading>
        <Text type="supporting" color="secondary" hasTabularNumbers xstyle={styles.grow}>
          {nodes} {nodes === 1 ? "node" : "nodes"}
        </Text>
        <IconButton size="sm" variant="ghost" label="Hide the contents" tooltip="Hide the contents" icon={<IconChevronLeft />} onClick={props.onClose} />
      </header>
      <div ref={body} {...stylex.props(styles.body)}>
        <TreeList items={items} density="compact" variant="noGuides" aria-label="The graph's contents" />
      </div>
    </section>
  );
}

const NONE: ReadonlySet<string> = new Set();

const styles = stylex.create({
  panel: {
    display: "flex",
    flexDirection: "column",
    minHeight: 0,
    overflow: "hidden",
    backgroundColor: colorVars["--color-background-surface"],
  },
  // Beside the notebook: its full height, a rule between them.
  pane: {
    height: "100%",
    borderInlineEndWidth: "1px",
    borderInlineEndStyle: "solid",
    borderInlineEndColor: colorVars["--color-border"],
  },
  // Over the canvas, as the Activity panel is.
  floating: {
    width: "260px",
    maxHeight: "min(560px, 60vh, 100cqh - 30px)",
    borderWidth: "1px",
    borderStyle: "solid",
    borderColor: colorVars["--color-border"],
    borderRadius: radiusVars["--radius-container"],
    boxShadow: shadowVars["--shadow-med"],
  },
  head: {
    display: "flex",
    alignItems: "center",
    gap: spacingVars["--spacing-2"],
    minHeight: "40px",
    paddingBlock: spacingVars["--spacing-1"],
    paddingInlineStart: spacingVars["--spacing-3"],
    paddingInlineEnd: spacingVars["--spacing-1"],
    borderBottomWidth: "1px",
    borderBottomStyle: "solid",
    borderBottomColor: colorVars["--color-border"],
  },
  grow: { flexGrow: 1 },
  body: {
    flexGrow: 1,
    minHeight: 0,
    overflow: "auto",
    paddingBlock: spacingVars["--spacing-1"],
    paddingInline: spacingVars["--spacing-1"],
  },
  mono: { fontFamily: typographyVars["--font-family-code"] },
});
