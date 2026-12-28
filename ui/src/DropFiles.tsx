import { useEffect, useRef, useState } from "react";
import * as stylex from "@stylexjs/stylex";
import { colorVars, radiusVars, shadowVars, spacingVars } from "@astryxdesign/core/theme/tokens.stylex";
import { Heading } from "@astryxdesign/core/Heading";
import { Text } from "@astryxdesign/core/Text";
import { VStack } from "@astryxdesign/core/VStack";
import { droppedFiles } from "./folders";
import { IconSpark, IconUpload } from "./icons";
import { notifyError } from "./toast";

/** Whether what is dragged is files from the desktop, not something of the page's own. */
const hasFiles = (e: DragEvent) => !!e.dataTransfer?.types.includes("Files");
/** Over the agent's panel: the files are for a question to it. */
const overAgent = (e: DragEvent) => e.target instanceof Element && !!e.target.closest("[data-drop=agent]");

/**
 * Files dragged from the desktop onto the project, wherever they are let go:
 * the window says where they would go, and a drop on the agent's panel is
 * for the agent. Off while the page has a use of its own for them (a view's
 * pictures) or a dialog is open over it.
 */
export function DropFiles(props: { on: boolean; folder: string | null; agent: boolean; onDrop: (files: File[], agent: boolean) => void }) {
  const [over, setOver] = useState<"project" | "agent" | null>(null);
  const now = useRef(props);
  now.current = props;
  const { on } = props;
  useEffect(() => {
    if (!on) return setOver(null);
    const move = (e: DragEvent) => {
      if (!hasFiles(e) || document.querySelector("dialog[open]")) return;
      e.preventDefault(); // or the browser opens the file in place of the page
      e.dataTransfer!.dropEffect = "copy";
      setOver(now.current.agent && overAgent(e) ? "agent" : "project");
    };
    // Leaving the window has no element it goes to; from one element to the next has.
    const leave = (e: DragEvent) => {
      if (e.relatedTarget === null) setOver(null);
    };
    const drop = (e: DragEvent) => {
      if (!hasFiles(e) || document.querySelector("dialog[open]")) return;
      e.preventDefault();
      setOver(null);
      const agent = now.current.agent && overAgent(e);
      droppedFiles(e.dataTransfer!).then(
        (files) => files.length && now.current.onDrop(files, agent),
        (err) => notifyError("Couldn't read what was dropped", err),
      );
    };
    window.addEventListener("dragenter", move);
    window.addEventListener("dragover", move);
    window.addEventListener("dragleave", leave);
    window.addEventListener("drop", drop);
    return () => {
      window.removeEventListener("dragenter", move);
      window.removeEventListener("dragover", move);
      window.removeEventListener("dragleave", leave);
      window.removeEventListener("drop", drop);
    };
  }, [on]);
  if (!over) return null;
  return (
    <div {...stylex.props(styles.over)} role="status">
      <VStack gap={1} hAlign="center" xstyle={styles.card}>
        <span {...stylex.props(styles.icon)}>{over === "agent" ? <IconSpark size={28} /> : <IconUpload size={28} />}</span>
        <Heading level={3}>{over === "agent" ? "Drop to ask the agent about them" : props.folder ? `Drop to add to ${props.folder}` : "Drop to add to this project"}</Heading>
        <Text color="secondary">{over === "agent" ? "They are kept in the project first" : "PDFs, spreadsheets, documents, pictures: any file"}</Text>
      </VStack>
    </div>
  );
}

const styles = stylex.create({
  // Nothing in it takes the pointer: the drag goes on being over what is under it.
  over: {
    position: "fixed",
    inset: 0,
    zIndex: 60,
    pointerEvents: "none",
    display: "grid",
    placeItems: "center",
    backgroundColor: `color-mix(in srgb, ${colorVars["--color-background-body"]} 70%, transparent)`,
    outlineWidth: "2px",
    outlineStyle: "dashed",
    outlineColor: colorVars["--color-accent"],
    outlineOffset: "-8px",
  },
  card: {
    paddingBlock: spacingVars["--spacing-6"],
    paddingInline: spacingVars["--spacing-8"],
    backgroundColor: colorVars["--color-background-surface"],
    borderRadius: radiusVars["--radius-container"],
    boxShadow: shadowVars["--shadow-med"],
  },
  icon: { color: colorVars["--color-accent"] },
});
