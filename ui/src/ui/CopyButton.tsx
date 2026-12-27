import { useState, type MouseEvent } from "react";
import type { StyleXStyles } from "@stylexjs/stylex";
import { Button } from "@astryxdesign/core/Button";
import { IconButton } from "@astryxdesign/core/IconButton";
import { IconCheck, IconClose, IconCopy } from "../icons";
import { COPY_WORDS, useCopy } from "./useCopy";

/**
 * The one way to copy something. Beside the text it copies it is the icon
 * alone; where that text is not on screen (a link, a query) `hasLabel` shows
 * its words, which name what is copied. The icon turns into a tick, or a
 * cross when the browser refuses, and the words stay as they are, so nothing
 * beside it moves. No toast: the answer is where the click was.
 */
export function CopyButton(props: {
  /** The text, or what fetches it. */
  text: string | (() => Promise<string>);
  /** What it does, naming what is copied: "Copy link". */
  label: string;
  hasLabel?: boolean;
  /** More than the label says, on hover. */
  tooltip?: string;
  size?: "sm" | "md";
  variant?: "ghost" | "secondary";
  /** The text could not be fetched. */
  onError?: (e: Error) => void;
  xstyle?: StyleXStyles;
}) {
  const { text, label, hasLabel, size = "sm", variant = hasLabel ? "secondary" : "ghost" } = props;
  const [state, copy] = useCopy();
  const [busy, setBusy] = useState(false);

  const onClick = async (e: MouseEvent) => {
    // Its row, cell or header may do something else on a click.
    e.stopPropagation();
    if (typeof text === "string") return void copy(text);
    setBusy(true);
    try {
      await copy(text());
    } catch (err) {
      props.onError?.(err as Error);
    } finally {
      setBusy(false);
    }
  };

  const shared = {
    label,
    size,
    variant,
    isLoading: busy,
    icon: state === "copied" ? <IconCheck /> : state === "failed" ? <IconClose /> : <IconCopy />,
    onClick: (e: MouseEvent) => void onClick(e),
    xstyle: props.xstyle,
  };
  const said = state === "idle" ? null : COPY_WORDS[state];
  return hasLabel ? (
    <Button {...shared} tooltip={said ?? props.tooltip} />
  ) : (
    <IconButton {...shared} tooltip={said ?? props.tooltip ?? label} />
  );
}
