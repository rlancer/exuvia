import { CodeEditor } from "./ui/CodeEditor";
import { QUERY } from "./OutputTable";

/** The overview's SQL box (Overview.tsx): CodeMirror, fetched on its own after the first screen. */
export default function QueryEditor(props: { value: string; onChange: (v: string) => void; dark: boolean }) {
  return <CodeEditor value={props.value} onChange={props.onChange} dark={props.dark} activeLine={false} extensions={QUERY} />;
}
