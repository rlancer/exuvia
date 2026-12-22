import { useEffect } from "react";
import { useToast } from "@astryxdesign/core/Toast";
import { declined } from "./runGate";
import { copyText } from "./ui/useCopy";

// Errors are raised from anywhere (a promise's catch, outside React); the
// page's one <Toasts /> shows them with Astryx's toast.
let show: ((text: string) => void) | null = null;
const waiting: string[] = [];

/** Say that something the user asked for did not happen. */
export function notifyError(what: string, e?: unknown) {
  if (declined(e)) return; // the person said no to a run: nothing went wrong
  const why = e instanceof Error ? e.message : e ? String(e) : "";
  const text = why ? `${what}: ${why}` : what;
  if (show) show(text);
  else waiting.push(text);
}

/** For a button's promise: `api.runStale().catch(failed("Couldn't start the run"))`. */
export const failed = (what: string) => (e: unknown) => notifyError(what, e);

/** Shows what `notifyError` raises. Mounted once per page. */
export function Toasts() {
  const showToast = useToast();
  useEffect(() => {
    show = (text) => void showToast({ body: text, type: "error", isAutoHide: true, autoHideDuration: 8000 });
    waiting.splice(0).forEach(show);
    return () => {
      show = null;
    };
  }, [showToast]);
  return null;
}

/** Copy text to the clipboard and say in a toast whether it was; `label` names what was copied. */
export function useCopyToast() {
  const showToast = useToast();
  return async (text: string, label: string) => {
    const done = await copyText(text);
    void showToast({
      body: done ? `${label} copied` : `Could not copy ${label.toLowerCase()}`,
      type: done ? "info" : "error",
      isAutoHide: true,
      autoHideDuration: 3000,
    });
  };
}
