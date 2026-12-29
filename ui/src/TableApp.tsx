import { useEffect } from "react";
import * as stylex from "@stylexjs/stylex";
import { colorVars, spacingVars } from "@astryxdesign/core/theme/tokens.stylex";
import { Button } from "@astryxdesign/core/Button";
import { HStack } from "@astryxdesign/core/HStack";
import { IconButton } from "@astryxdesign/core/IconButton";
import { Selector } from "@astryxdesign/core/Selector";
import { useAccess } from "./Access";
import { HUB_PROJECT } from "./api";
import { HUB_HOME } from "./appHost";
import { projectRoot } from "./appMode";
import { Brand } from "./Brand";
import { tableUrl } from "./hubUrls";
import { IconMoon, IconSun } from "./icons";
import { SignedInAs } from "./Me";
import { EditPane } from "./TablePage";
import { useColorMode } from "./theme/colorMode";

/**
 * One editable table by itself, at `?table=<name>`: the page of somebody who
 * was given it to fill in and has nothing else of the project
 * (exuvia/table_grants.py). The same editor as the workbench's Data tab, with
 * no way from it to a node, a query or a download.
 */
export default function TableApp({ table }: { table: string }) {
  const { access, canRun, isAppReader } = useAccess();
  const [dark, toggleTheme] = useColorMode();
  const given = access?.tables ?? [];
  const reads = !access || (access.role !== null && !isAppReader);
  useEffect(() => {
    document.title = `${table} · exuvia`;
  }, [table]);
  return (
    <div {...stylex.props(styles.page)}>
      <header {...stylex.props(styles.bar)}>
        <Brand home={HUB_PROJECT ? HUB_HOME : undefined}>{access?.name ?? HUB_PROJECT ?? undefined}</Brand>
        {given.length > 1 && given.includes(table) && (
          <Selector size="sm" label="Table" isLabelHidden value={table} options={given} onChange={(t) => t && location.assign(tableUrl(HUB_PROJECT!, t))} />
        )}
        <span {...stylex.props(styles.grow)} />
        <HStack gap={0.5} vAlign="center">
          {reads && <Button size="sm" variant="ghost" label="Open the project" href={`${projectRoot(HUB_PROJECT)}#data/${table}`} />}
          <IconButton variant="ghost" label={dark ? "Light theme" : "Dark theme"} tooltip={dark ? "Light theme" : "Dark theme"} icon={dark ? <IconSun /> : <IconMoon />} onClick={toggleTheme} />
          <SignedInAs hub />
        </HStack>
      </header>
      <main {...stylex.props(styles.main)}>
        <EditPane node={{ name: table }} canEdit={(reads && canRun) || given.includes(table)} />
      </main>
    </div>
  );
}

const styles = stylex.create({
  page: { display: "flex", flexDirection: "column", height: "100dvh", overflow: "hidden", backgroundColor: colorVars["--color-background-body"] },
  bar: {
    display: "flex",
    alignItems: "center",
    gap: spacingVars["--spacing-2"],
    flexShrink: 0,
    minHeight: "48px",
    paddingInline: spacingVars["--spacing-4"],
    backgroundColor: colorVars["--color-background-surface"],
    borderBottomWidth: "1px",
    borderBottomStyle: "solid",
    borderBottomColor: colorVars["--color-border"],
  },
  grow: { flexGrow: 1 },
  main: { display: "flex", flexGrow: 1, minWidth: 0, minHeight: 0 },
});
