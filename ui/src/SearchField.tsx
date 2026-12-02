import * as stylex from "@stylexjs/stylex";
import { Button } from "@astryxdesign/core/Button";
import { HStack } from "@astryxdesign/core/HStack";
import { Kbd } from "@astryxdesign/core/Kbd";
import { Text } from "@astryxdesign/core/Text";
import { colorVars } from "@astryxdesign/core/theme/tokens.stylex";
import { IconSearch } from "./icons";

/**
 * A small field in the app bar that opens the command menu (CommandMenu.tsx),
 * so the menu can be found without knowing Ctrl+K: it names the shortcut.
 * It is a button, not an input: typing happens in the menu. Narrow, it is
 * the icon alone.
 *
 * It wears the bar's own ground, outlined in the bar's border and shaded
 * along its top inside edge, so it reads as a field set into the bar; the
 * button's hover and press still fill it.
 */
export function SearchField(props: { onOpen: () => void; isIconOnly?: boolean }) {
  return (
    <Button
      label="Search and commands"
      icon={<IconSearch />}
      isIconOnly={props.isIconOnly}
      tooltip={props.isIconOnly ? "Search and commands" : undefined}
      onClick={props.onOpen}
      xstyle={styles.field}
    >
      <HStack gap={4} vAlign="center">
        <Text color="secondary">Search</Text>
        <Kbd keys="mod+k" />
      </HStack>
    </Button>
  );
}

const styles = stylex.create({
  field: {
    backgroundColor: colorVars["--color-background-surface"],
    boxShadow: `inset 0 0 0 1px ${colorVars["--color-border"]}, var(--exuvia-shadow-inset)`,
  },
});
