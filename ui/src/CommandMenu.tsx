import { useMemo, useRef } from "react";
import * as stylex from "@stylexjs/stylex";
import { spacingVars } from "@astryxdesign/core/theme/tokens.stylex";
import { CommandPalette, CommandPaletteInput, useCommandPaletteContext } from "@astryxdesign/core/CommandPalette";
import { HStack } from "@astryxdesign/core/HStack";
import { Kbd } from "@astryxdesign/core/Kbd";
import { Text } from "@astryxdesign/core/Text";
import type { SearchableItem, SearchSource } from "@astryxdesign/core/Typeahead";
import { search, type Command, type Group } from "./commands";
import { IconSpark } from "./icons";
import { StateDot } from "./ui/state";

type Item = SearchableItem<{ group: string; command: Command }>;

const item = (c: Command): Item => ({ id: c.id, label: c.label, auxiliaryData: { group: c.group, command: c } });

/**
 * The command menu, opened with Ctrl+K (⌘K on a Mac) on every page: in the
 * workbench a node, view, document or helper to go to, and what the
 * workbench can be told to do; on a hub, its pages, groups and other
 * projects (hubCommands.tsx) everywhere; all found by typing. With the agent
 * on, what is typed can be sent to it as it is.
 *
 * `commands` is read when the menu searches, so it lists the project as it is
 * then without the menu being made again on every change.
 */
export interface CommandMenuProps {
  isOpen: boolean;
  onOpenChange: (open: boolean) => void;
  commands: () => Command[];
  /** Send what is typed to the agent; absent where there is no agent. */
  onAsk?: (prompt: string) => void;
  /** The order of its sections before anything is typed, where it is not the workbench's. */
  order?: readonly Group[];
  placeholder?: string;
  /** What was typed before the field had focus (LazyCommandMenu, hubCommands.tsx), asked once it has. */
  takeTyped?: () => string;
}

export function CommandMenu(props: CommandMenuProps) {
  const latest = useRef(props);
  latest.current = props;
  // What the menu lists now, by id, for the one picked.
  const shown = useRef(new Map<string, Command>());

  const source = useMemo<SearchSource<Item>>(() => {
    const find = (query: string): Item[] => {
      const { commands, onAsk, order } = latest.current;
      const found = search(commands(), query, order);
      const q = query.trim();
      if (onAsk && q) {
        found.push({ id: "ask", label: `Ask the agent: ${q}`, group: "Agent", icon: <IconSpark />, run: () => onAsk(q) });
      }
      shown.current = new Map(found.map((c) => [c.id, c]));
      return found.map(item);
    };
    return { search: find, bootstrap: () => find("") };
  }, []);

  return (
    <CommandPalette<Item>
      label="Search and commands"
      isOpen={props.isOpen}
      onOpenChange={props.onOpenChange}
      searchSource={source}
      input={<MenuInput placeholder={props.placeholder ?? "Go to a node, view or doc, or run a command"} takeTyped={props.takeTyped} />}
      emptySearchText="Nothing matches"
      onValueChange={(id) => {
        const c = shown.current.get(id);
        // After the menu has closed and given focus back, so a dialog the command opens keeps it.
        if (c) setTimeout(c.run, 0);
      }}
      renderItem={(it) => {
        const c = it.auxiliaryData!.command;
        return (
          <HStack gap={2} vAlign="center" xstyle={styles.row}>
            <span {...stylex.props(styles.lead)}>{c.state ? <StateDot state={c.state} /> : c.icon}</span>
            <Text maxLines={1} xstyle={styles.label}>
              {c.label}
            </Text>
            {c.detail && (
              <Text type="supporting" color="secondary" maxLines={1} xstyle={styles.detail}>
                {c.detail}
              </Text>
            )}
            {c.shortcut && <Kbd keys={c.shortcut} xstyle={styles.end} />}
          </HStack>
        );
      }}
    />
  );
}

/** The menu's field: Enter takes the best match, and what was typed before it had focus is put in it. */
function MenuInput(props: { placeholder: string; takeTyped?: () => string }) {
  const palette = useCommandPaletteContext();
  return (
    <CommandPaletteInput
      placeholder={props.placeholder}
      onFocus={() => {
        const typed = props.takeTyped?.();
        // After the palette's first search (of nothing, on opening), which the dialog's focus can come before.
        if (typed) setTimeout(() => palette?.setSearch(typed), 0);
      }}
      onKeyDown={(e) => {
        // Enter with nothing highlighted takes the best match, as typing a name and pressing Enter means.
        if (e.key !== "Enter" || e.nativeEvent.isComposing || e.currentTarget.getAttribute("aria-activedescendant")) return;
        const list = document.getElementById(e.currentTarget.getAttribute("aria-controls") ?? "");
        const first = list?.querySelector<HTMLElement>('[role="option"]:not([aria-disabled="true"])');
        if (!first) return;
        e.preventDefault();
        first.click();
      }}
    />
  );
}

const styles = stylex.create({
  row: { flexGrow: 1, minWidth: 0 },
  // Every row's label starts in the same place, with an icon, a node's dot, or nothing.
  lead: { display: "inline-flex", justifyContent: "center", alignItems: "center", width: "16px", flexShrink: 0 },
  label: { flexShrink: 0, maxWidth: "60%" },
  detail: { flexGrow: 1, flexShrink: 1, minWidth: 0 },
  end: { marginInlineStart: "auto", paddingInlineStart: spacingVars["--spacing-2"] },
});
