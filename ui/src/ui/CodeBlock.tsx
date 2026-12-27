import { CodeBlock as AstryxCodeBlock, type CodeBlockProps } from "@astryxdesign/core/CodeBlock";
import { CopyButton } from "./CopyButton";

/**
 * Astryx's highlighted code, with the app's own Copy in place of its: that
 * one copies nothing on a hub served over plain http, where there is no
 * clipboard API.
 */
export function CodeBlock(props: Omit<CodeBlockProps, "hasCopyButton" | "endContent" | "onCopy" | "onCopyError">) {
  return <AstryxCodeBlock {...props} hasCopyButton={false} endContent={<CopyButton text={props.code} label="Copy code" />} />;
}
