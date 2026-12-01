import { Button } from "@astryxdesign/core/Button";
import { HStack } from "@astryxdesign/core/HStack";
import { Kbd } from "@astryxdesign/core/Kbd";
import { Text } from "@astryxdesign/core/Text";
import { IconSearch } from "./icons";

/**
 * A small field in the app bar that opens the command menu (CommandMenu.tsx),
 * so the menu can be found without knowing Ctrl+K: it names the shortcut.
 * It is a button, not an input: typing happens in the menu. Narrow, it is
 * the icon alone.
 */
export function SearchField(props: { onOpen: () => void; isIconOnly?: boolean }) {
  return (
    <Button
      label="Search and commands"
      icon={<IconSearch />}
      isIconOnly={props.isIconOnly}
      tooltip={props.isIconOnly ? "Search and commands" : undefined}
      onClick={props.onOpen}
    >
      <HStack gap={4} vAlign="center">
        <Text color="secondary">Search</Text>
        <Kbd keys="mod+k" />
      </HStack>
    </Button>
  );
}
