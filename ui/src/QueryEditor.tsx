import { memo } from "react";
import { CodeEditor } from "./ui/CodeEditor";
import { QUERY } from "./OutputTable";

/**
 * The overview's SQL box (Overview.tsx): CodeMirror, fetched on its own after
 * the first screen. Memo'd: the overview is drawn again with every snapshot
 * of the project, the box only when its text or the colour mode changes.
 */
export default memo(function QueryEditor(props: { value: string; onChange: (v: string) => void; dark: boolean }) {
  return <CodeEditor value={props.value} onChange={props.onChange} dark={props.dark} activeLine={false} extensions={QUERY} />;
});
