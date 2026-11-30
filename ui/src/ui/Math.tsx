import katex from "katex";
import "katex/dist/katex.min.css";
import * as stylex from "@stylexjs/stylex";
import { colorVars } from "@astryxdesign/core/theme/tokens.stylex";

const styles = stylex.create({
  // KaTeX lifts sub- and superscripts with invisible struts taller than the
  // line, which sit over the line above: without this a link there can't be
  // clicked. Maths is not interactive, so it lets the pointer through.
  through: { pointerEvents: "none" },
});

/**
 * A `$…$` or `$$…$$` expression typeset by KaTeX. Its own chunk, with KaTeX's
 * stylesheet and fonts: fetched the first time a page shows maths.
 *
 * KaTeX escapes the expression and, with `trust` off (its default), refuses
 * the commands that could add links, classes or HTML, so its markup is safe
 * to set. An expression it can't parse shows as written, in the error colour.
 */
export default function MathExpression({ value, display }: { value: string; display: "inline" | "block" }) {
  const html = katex.renderToString(value, {
    displayMode: display === "block",
    throwOnError: false,
    errorColor: colorVars["--color-text-error"],
    output: "htmlAndMathml",
    // No rule or space wider than a line: `\rule{200em}{1em}` must not stretch the page.
    maxSize: 40,
  });
  return display === "block" ? (
    <div {...stylex.props(styles.through)} dangerouslySetInnerHTML={{ __html: html }} />
  ) : (
    <span {...stylex.props(styles.through)} dangerouslySetInnerHTML={{ __html: html }} />
  );
}
