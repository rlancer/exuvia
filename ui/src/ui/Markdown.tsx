import { lazy, Suspense } from "react";
import * as stylex from "@stylexjs/stylex";
import { spacingVars } from "@astryxdesign/core/theme/tokens.stylex";
import { Link } from "@astryxdesign/core/Link";
import { Text } from "@astryxdesign/core/Text";
import type { MarkdownComponents, MarkdownProps } from "@astryxdesign/core/Markdown";

/**
 * Astryx's Markdown renderer, fetched the first time something shows Markdown
 * (an agent's reply, a node's docstring in the notebook): a page with none
 * costs nothing. `Markdown` below shows the text as written until it is here.
 */
const AstryxMarkdown = lazy(() => import("@astryxdesign/core/Markdown").then((m) => ({ default: m.Markdown })));

/** Its code block, which comes with it. */
const LazyCode = lazy(() => import("@astryxdesign/core/CodeBlock").then((m) => ({ default: m.CodeBlock })));

/** KaTeX, fetched only once a text actually has maths in it. */
const LazyMath = lazy(() => import("./Math"));

/**
 * `$…$` inline and `$$…$$` on lines of their own, typeset; until KaTeX has
 * loaded, the expression as written. Astryx decides what is maths: a price
 * ("$5 to $10"), a SQL parameter ("$as_of") and a code span stay text.
 */
const math: NonNullable<MarkdownComponents["math"]> = ({ value, display }) => (
  <Suspense fallback={display === "block" ? `$$${value}$$` : `$${value}$`}>
    <LazyMath value={value} display={display} />
  </Suspense>
);

/** What a Markdown image shows as: itself when it is `inline`, a link to open when it is `link`, else its alt text. */
export function imageAs(src: string): "inline" | "link" | "text" {
  if (/^data:image\/(png|jpe?g|gif|webp);base64,[a-z0-9+/=\s]+$/i.test(src)) return "inline";
  return /^https?:\/\//i.test(src) ? "link" : "text";
}

/**
 * An image in Markdown is not fetched. The text is someone else's (a node's
 * docstring in a shared project, an agent's reply), and an `<img>` makes
 * every reader's browser ask for its address, signed in when it is this
 * server's: a way to follow who reads, and how a reply written under a
 * prompt injection sends out what it was shown. An image that carries its
 * own bytes (`data:image/png;base64,…`) is drawn; one at an address is a
 * link to open.
 */
const image: NonNullable<MarkdownComponents["image"]> = ({ src, alt }) => {
  const as = imageAs(src);
  if (as === "inline") return <img src={src} alt={alt} {...stylex.props(styles.image)} />;
  if (as === "link")
    return (
      <Link href={src} isExternalLink>
        {alt || src}
      </Link>
    );
  return <>{alt}</>;
};

/**
 * Code scrolls sideways where it is wider than its block. Astryx wraps it at
 * any letter, which in the agent's narrow chat reads as other code: the 400
 * of a formula became "40" and, on the next line, "0".
 */
const code: NonNullable<MarkdownComponents["code"]> = ({ code: text, language }) => (
  <div {...stylex.props(styles.code)}>
    <Suspense fallback={<Text type="code">{text}</Text>}>
      <LazyCode code={text} language={language || "plaintext"} isCollapsible width="100%" />
    </Suspense>
  </div>
);

const styles = stylex.create({
  code: { maxWidth: "100%", whiteSpace: "pre-wrap", marginBlock: spacingVars["--spacing-2"] },
  image: { maxWidth: "100%" },
  plain: { whiteSpace: "pre-wrap", overflowWrap: "anywhere" },
  width: (w: number | string) => ({ maxWidth: w }),
});

/** Markdown as the text shown until the renderer is here. An image that carries its own bytes goes without them: they can be pages of base64. */
export function asPlain(text: string): string {
  return text.replace(/(data:image\/[a-z0-9.+-]+);base64,[a-z0-9+/=]*/gi, "$1");
}

/**
 * Markdown as exuvia shows it everywhere: Astryx's, with maths typeset and
 * images not fetched. It waits for the renderer itself, as the plain text:
 * without a Suspense of its own the first Markdown on a page takes away
 * everything up to the nearest one, which can be the whole workbench.
 * `plain` is that text where it is not `children`.
 */
export function Markdown({ plain, ...props }: MarkdownProps & { plain?: string }) {
  return (
    <Suspense
      fallback={
        <Text display="block" xstyle={[styles.plain, styles.width(props.contentWidth ?? 680)]}>
          {asPlain(plain ?? props.children)}
        </Text>
      }
    >
      <AstryxMarkdown {...props} components={{ math, image, code, ...props.components }} />
    </Suspense>
  );
}
