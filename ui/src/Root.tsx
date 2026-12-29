import { Component, Suspense, type ReactNode } from "react";
import * as stylex from "@stylexjs/stylex";
import { colorVars, spacingVars, typeScaleVars, typographyVars } from "@astryxdesign/core/theme/tokens.stylex";
import { Theme } from "@astryxdesign/core/theme";
import { LayerProvider } from "@astryxdesign/core/Layer";
import { Button } from "@astryxdesign/core/Button";
import { EmptyState } from "@astryxdesign/core/EmptyState";
import { isReloading } from "./chunks";
import { DemoNotice } from "./DemoNotice";
// The theme as `bun run theme` built it from theme/exuviaTheme.ts; its CSS is imported in main.tsx.
import { exuviaTheme } from "./theme/exuvia";
import { ColorModeProvider, useThemeMode } from "./theme/colorMode";
import { SignedOut } from "./SignedOut";
import { Toasts } from "./toast";

const styles = stylex.create({
  page: {
    minHeight: "100dvh",
    backgroundColor: colorVars["--color-background-body"],
    color: colorVars["--color-text-primary"],
    fontFamily: typographyVars["--font-family-body"],
    fontSize: typeScaleVars["--text-body-size"],
    lineHeight: typeScaleVars["--text-body-leading"],
    WebkitFontSmoothing: "antialiased",
  },
  failed: { paddingBlock: spacingVars["--spacing-12"] },
});

/**
 * What the page shows when it could not be drawn: a piece of the app that
 * did not load (chunks.ts), or an error while drawing. Without it the page
 * goes blank.
 */
class Failed extends Component<{ children: ReactNode }, { error: unknown }> {
  state = { error: null as unknown };
  static getDerivedStateFromError(error: unknown) {
    return { error };
  }
  render() {
    if (this.state.error === null) return this.props.children;
    if (isReloading()) return null;
    return (
      <EmptyState
        xstyle={styles.failed}
        title="This page could not be shown"
        description={this.state.error instanceof Error ? this.state.error.message : String(this.state.error)}
        actions={<Button variant="primary" label="Reload" onClick={() => location.reload()} />}
      />
    );
  }
}

/** What every page of the app stands in: the colour mode, the exuvia theme and the page's ground,
 * and the notice that the page has been signed out. */
export function Root({ children }: { children: ReactNode }) {
  return (
    <ColorModeProvider>
      <Themed>{children}</Themed>
    </ColorModeProvider>
  );
}

function Themed({ children }: { children: ReactNode }) {
  return (
    <Theme theme={exuviaTheme} mode={useThemeMode()}>
      <LayerProvider toast={{ position: "bottomStart" }}>
        <div {...stylex.props(styles.page)}>
          <Failed>
            <Suspense fallback={null}>{children}</Suspense>
          </Failed>
          <SignedOut />
          <DemoNotice />
          <Toasts />
        </div>
      </LayerProvider>
    </Theme>
  );
}
