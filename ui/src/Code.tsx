import * as stylex from "@stylexjs/stylex";
import { borderVars, colorVars, radiusVars, sizeVars, spacingVars, typeScaleVars, typographyVars } from "@astryxdesign/core/theme/tokens.stylex";
import { CopyButton } from "./ui/CopyButton";

const styles = stylex.create({
  // One block on the code ground: the text, and the button that copies it in its corner.
  block: {
    display: "flex",
    alignItems: "flex-start",
    gap: spacingVars["--spacing-2"],
    minWidth: 0,
    padding: spacingVars["--spacing-1"],
    paddingInlineStart: spacingVars["--spacing-3"],
    backgroundColor: "var(--exuvia-code-background)",
    borderWidth: borderVars["--border-width"],
    borderStyle: "solid",
    borderColor: colorVars["--color-border"],
    borderRadius: radiusVars["--radius-container"],
  },
  text: {
    flexGrow: 1,
    flexBasis: 0,
    minWidth: 0,
    margin: 0,
    // One line of text sits level with the button beside it.
    paddingBlock: `calc((${sizeVars["--size-element-sm"]} - 1lh) / 2)`,
    fontFamily: typographyVars["--font-family-code"],
    fontSize: typeScaleVars["--text-code-size"],
    lineHeight: 1.5,
    color: colorVars["--color-text-primary"],
    whiteSpace: "pre-wrap",
    overflowWrap: "break-word",
    fontVariantLigatures: "none",
  },
  // Prose to copy (a prompt): the body's face, and a height it scrolls in.
  prose: {
    fontFamily: typographyVars["--font-family-body"],
    fontSize: typeScaleVars["--text-body-size"],
    maxHeight: "240px",
    overflowY: "auto",
  },
  tok: { whiteSpace: "pre" },
  copy: { flexShrink: 0 },
});

/** A block of text to copy, with a button that copies it; `label` names what it is ("Copy token") where it is not a command or code. */
export function Code(props: { text: string; wrap?: boolean; label?: string }) {
  return (
    <div {...stylex.props(styles.block)}>
      <pre {...stylex.props(styles.text, props.wrap && styles.prose)}>
        {props.wrap
          ? props.text
          : // Lines break only at spaces: a browser would also break after `-`, splitting `--url`.
            props.text.split(/( )/).map((part, i) => (part === " " ? " " : <span key={i} {...stylex.props(styles.tok)}>{part}</span>))}
      </pre>
      <CopyButton text={props.text} label={props.label ?? "Copy"} xstyle={styles.copy} />
    </div>
  );
}
