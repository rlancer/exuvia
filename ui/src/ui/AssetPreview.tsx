import { useState } from "react";
import * as stylex from "@stylexjs/stylex";
import { colorVars, spacingVars } from "@astryxdesign/core/theme/tokens.stylex";
import { Text } from "@astryxdesign/core/Text";
import { VStack } from "@astryxdesign/core/VStack";
import { fmtBytes } from "../util";
import { assetBytes, isPicture } from "../views/assets";

/**
 * A view's picture, font, sound or model (views/assets.ts) where a text file
 * would show its text: the picture itself, and the size of it. `source` is
 * its data: URL; `before`, the version it is compared with, when it changed;
 * `use`, how the view's code uses it.
 */
export function AssetPreview({ path, source, before, beforeLabel, use }: { path: string; source: string; before?: string; beforeLabel?: string; use?: string }) {
  return (
    <div {...stylex.props(styles.pane)}>
      {before && <Version path={path} source={before} label={beforeLabel} />}
      <Version path={path} source={source} label={before ? "This version" : undefined} use={use} />
    </div>
  );
}

function Version({ path, source, label, use }: { path: string; source: string; label?: string; use?: string }) {
  const [size, setSize] = useState<string | null>(null);
  const facts = [label, size, fmtBytes(assetBytes(source))].filter(Boolean).join(" · ");
  return (
    <VStack gap={2} hAlign="center" xstyle={styles.version}>
      {isPicture(path) ? (
        <img src={source} alt={path} onLoad={(e) => setSize(`${e.currentTarget.naturalWidth} × ${e.currentTarget.naturalHeight}`)} {...stylex.props(styles.picture)} />
      ) : (
        <Text type="code">{path.slice(path.lastIndexOf("/") + 1)}</Text>
      )}
      <Text type="supporting" color="secondary" hasTabularNumbers>
        {facts}
      </Text>
      {use && (
        <Text type="code" color="secondary" justify="center" xstyle={styles.use}>
          {use}
        </Text>
      )}
    </VStack>
  );
}

const styles = stylex.create({
  pane: {
    display: "flex",
    flexWrap: "wrap",
    alignItems: "center",
    justifyContent: "center",
    gap: spacingVars["--spacing-6"],
    flexGrow: 1,
    minHeight: 0,
    overflow: "auto",
    padding: spacingVars["--spacing-6"],
    backgroundColor: colorVars["--color-background-muted"],
  },
  version: { minWidth: 0, maxWidth: "100%" },
  use: { overflowWrap: "anywhere" },
  picture: { display: "block", maxWidth: "100%", maxHeight: "60vh", objectFit: "contain" },
});
