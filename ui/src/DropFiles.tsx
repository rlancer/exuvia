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
 * for the agent. It comes before what is under the pointer, or an editor would
 * paste the file into the code. Off while the page has a use of its own for
 * them (a view's pictures), a dialog is open over it, or the person can't add
 * any: they are refused then, as a browser left to itself opens a dropped file
 * in place of the page, and what was on it is lost.
 */
export function DropFiles(props: { on: boolean; folder: string | null; agent: boolean; onDrop: (files: File[], agent: boolean, dropped: string | null) => void }) {
  const [over, setOver] = useState<"project" | "agent" | null>(null);
  const now = useRef(props);
  now.current = props;
  const { on } = props;
  useEffect(() => {
    const refuse = (e: DragEvent) => {
      // Something on the page took it, or it is a field for files, which takes it by itself.
      if (!hasFiles(e) || e.defaultPrevented || (e.target instanceof Element && e.target.closest("input[type=file]"))) return;
      e.preventDefault();
      e.dataTransfer!.dropEffect = "none";
    };
    const kinds = ["dragenter", "dragover", "drop"] as const;
    kinds.forEach((k) => window.addEventListener(k, refuse));
    return () => kinds.forEach((k) => window.removeEventListener(k, refuse));
  }, []);
  useEffect(() => {
    if (!on) return setOver(null);
    const move = (e: DragEvent) => {
      if (!hasFiles(e) || document.querySelector("dialog[open]")) return;
      e.preventDefault();
      e.stopPropagation();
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
      e.stopPropagation();
      setOver(null);
      const agent = now.current.agent && overAgent(e);
      droppedFiles(e.dataTransfer!).then(
        ({ files, folder }) => (files.length ? now.current.onDrop(files, agent, folder) : notifyError("There is no file in what you dropped")),
        (err) => notifyError("Couldn't read what was dropped", err),
      );
    };
    window.addEventListener("dragenter", move, true);
    window.addEventListener("dragover", move, true);
    window.addEventListener("dragleave", leave);
    window.addEventListener("drop", drop, true);
    return () => {
      window.removeEventListener("dragenter", move, true);
      window.removeEventListener("dragover", move, true);
      window.removeEventListener("dragleave", leave);
      window.removeEventListener("drop", drop, true);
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
