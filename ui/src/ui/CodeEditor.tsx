import { useMemo, useRef } from "react";
import CodeMirror, { EditorState, EditorView, Prec, keymap, type Extension, type ReactCodeMirrorProps } from "@uiw/react-codemirror";
import * as stylex from "@stylexjs/stylex";

/**
 * The editor's skin, in CodeMirror's own theme API: the app's code ground,
 * its mono, and the theme's rules and text. The values are the theme's
 * custom properties, so the editor follows the colour mode with the page.
 * Highest precedence: CodeMirror's own dark theme sets a ground too.
 */
const skin = Prec.highest(EditorView.theme({
  "&": { height: "100%", fontSize: "var(--text-code-size)", backgroundColor: "var(--exuvia-code-background)" },
  "&.cm-focused": { outline: "none" },
  ".cm-scroller": { fontFamily: "var(--font-family-code)", lineHeight: "1.5" },
  ".cm-gutters": {
    backgroundColor: "var(--exuvia-code-background)",
    borderRight: "1px solid var(--color-border)",
    color: "var(--color-text-disabled)",
  },
  // A saved version shown as a diff (History.tsx): what was added, what went, what is folded away.
  ".cm-changedLine": { backgroundColor: "color-mix(in srgb, var(--color-success) 12%, transparent) !important" },
  ".cm-deletedChunk": { backgroundColor: "color-mix(in srgb, var(--color-error) 12%, transparent) !important" },
  ".cm-collapsedLines": { backgroundColor: "var(--color-background-muted)", color: "var(--color-text-secondary)" },
  // Completion (sqlComplete.ts): the list, and the panel beside it with a DuckDB function's signatures and docs.
  ".cm-tooltip.cm-tooltip-autocomplete > ul": { fontFamily: "var(--font-family-code)", fontSize: "var(--text-code-size)" },
  ".cm-completionDetail": { color: "var(--color-text-secondary)", fontStyle: "normal", marginLeft: "var(--spacing-3)" },
  ".cm-tooltip-autocomplete ul li[aria-selected] .cm-completionDetail": { color: "inherit", opacity: 0.85 },
  ".cm-tooltip.cm-completionInfo": { maxWidth: "420px", whiteSpace: "pre-wrap", fontSize: "var(--text-code-size)" },
  ".cm-sql-info": { display: "flex", flexDirection: "column", gap: "var(--spacing-1)", fontFamily: "var(--font-family-body)" },
  ".cm-sql-signature": { fontFamily: "var(--font-family-code)", color: "var(--color-text-primary)" },
  ".cm-sql-description": { color: "var(--color-text-primary)" },
  ".cm-sql-example": { fontFamily: "var(--font-family-code)", color: "var(--color-text-secondary)" },
}));

/**
 * One line, as an input is (`onEnter`): no gutter, the text centred in the
 * box, scrolling sideways rather than wrapping, on the ground of the box
 * it is in.
 */
const lineSkin = Prec.highest(EditorView.theme({
  "&": { backgroundColor: "transparent" },
  ".cm-scroller": { alignItems: "center", overflowY: "hidden", scrollbarWidth: "none" },
  ".cm-content": { padding: "0" },
  ".cm-line": { padding: "0" },
}));

/** Whatever is typed or pasted stays on one line: a line break becomes a space. */
const oneLine = EditorState.transactionFilter.of((tr) => {
  if (!tr.docChanged || tr.newDoc.lines === 1) return tr;
  const text = tr.newDoc.toString().replace(/\r?\n/g, " ");
  return [tr, { changes: { from: 0, to: tr.newDoc.length, insert: text }, selection: { anchor: Math.min(tr.newSelection.main.head, text.length) }, sequential: true }];
});

const styles = stylex.create({
  editor: { flexGrow: 1, minHeight: 0, minWidth: 0, overflow: "auto" },
});

/**
 * Every code editor in the app: CodeMirror in the app's skin, filling the
 * column it is in (its parent is a flex column with a height). Lines wrap.
 * `extensions` adds the language (lang.ts) and anything else.
 *
 * With `onEnter` it is one line, an input's: Enter calls it (unless a
 * completion is open: Enter takes that), and the parent box gives it its
 * height, border and ground.
 */
export function CodeEditor(
  props: Omit<ReactCodeMirrorProps, "theme" | "height" | "style" | "className" | "extensions"> & {
    dark: boolean;
    extensions?: Extension[];
    /** Highlight the line the cursor is on (an editor) or not (a read-only view). */
    activeLine?: boolean;
    /** One line, Enter calling this. */
    onEnter?: () => void;
  },
) {
  const { dark, extensions = [], activeLine = true, onEnter, ...rest } = props;
  const enter = useRef(onEnter);
  enter.current = onEnter;
  const line = !!onEnter;
  const all = useMemo(
    () =>
      line
        ? [
            ...extensions,
            oneLine,
            Prec.high(keymap.of([{ key: "Enter", run: () => (enter.current?.(), true) }])),
            skin,
            lineSkin,
          ]
        : [...extensions, EditorView.lineWrapping, skin],
    [extensions, line],
  );
  return (
    <CodeMirror
      {...rest}
      {...stylex.props(styles.editor)}
      theme={dark ? "dark" : "light"}
      height="100%"
      extensions={all}
      basicSetup={
        line
          ? { lineNumbers: false, foldGutter: false, highlightActiveLine: false, highlightActiveLineGutter: false }
          : { foldGutter: false, highlightActiveLine: activeLine }
      }
    />
  );
}
