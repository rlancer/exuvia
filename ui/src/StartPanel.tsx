import { useState } from "react";
import * as stylex from "@stylexjs/stylex";
import { colorVars, spacingVars } from "@astryxdesign/core/theme/tokens.stylex";
import { Button } from "@astryxdesign/core/Button";
import { ChatComposer } from "@astryxdesign/core/Chat";
import { EmptyState } from "@astryxdesign/core/EmptyState";
import { Heading } from "@astryxdesign/core/Heading";
import { HStack } from "@astryxdesign/core/HStack";
import { List, ListItem } from "@astryxdesign/core/List";
import { Text } from "@astryxdesign/core/Text";
import { VStack } from "@astryxdesign/core/VStack";
import { Mark } from "./Brand";
import { STARTERS } from "./chat";
import { pickFiles } from "./folders";
import { IconCode, IconLayers, IconSpark, IconUpload } from "./icons";

/** Where the project's conversation with the agent is: none yet, in sight beside this, or saved with its panel closed. */
export type StartChat = "none" | "open" | "closed";

/**
 * The main area of a project with nothing in it, in place of the canvas and
 * the inspector: one question, the agent's box to answer it in, and the
 * ways to start without the agent: files (dropped anywhere, too), a step, a
 * data source. The first node (or view) brings the
 * workbench.
 */
export function StartPanel(props: {
  canEdit: boolean;
  /** Whether the agent is on; null until the server has said. */
  aiOn: boolean | null;
  chat: StartChat;
  onAsk: (prompt: string) => void;
  onOpenAgent: () => void;
  onNewNode: () => void;
  onSources: () => void;
  onFiles: (files: File[]) => void;
}) {
  const { canEdit, aiOn, chat } = props;
  const [input, setInput] = useState("");

  if (!canEdit)
    return (
      <section {...stylex.props(styles.frame)}>
        <EmptyState xstyle={styles.middle} icon={<Mark size={40} />} title="Nothing here yet" headingLevel={2} />
      </section>
    );
  // The agent's box or the buttons alone: not one and then the other.
  if (aiOn === null) return <section {...stylex.props(styles.frame)} />;

  const lead = !aiOn;
  return (
    <section {...stylex.props(styles.frame)} aria-label="Start the project">
      <VStack gap={6} hAlign="center" xstyle={styles.middle}>
        <VStack gap={3} hAlign="center">
          <Mark size={40} />
          <Heading level={2} justify="center">
            {/* Beside the conversation, where it was answered, the question is not asked again. */}
            {aiOn && chat === "open" ? "What you build shows up here" : "What do you want to build?"}
          </Heading>
          {aiOn && chat === "closed" && <Button variant="primary" label="Back to the conversation" icon={<IconSpark />} onClick={props.onOpenAgent} />}
        </VStack>
        {aiOn && chat === "none" && (
          <VStack gap={3} width="100%">
            <ChatComposer value={input} onChange={setInput} onSubmit={props.onAsk} placeholder="Describe it, and the agent builds it…" />
            <List density="compact" hasDividers>
              {STARTERS.map((s) => (
                <ListItem key={s} label={<Text color="secondary">{s}</Text>} onClick={() => props.onAsk(s)} />
              ))}
            </List>
          </VStack>
        )}
        <VStack gap={2} hAlign="center">
          {aiOn && (
            <Text type="supporting" color="secondary">
              Or start yourself: drop files here, or
            </Text>
          )}
          <HStack gap={2} wrap="wrap" hAlign="center">
            <Button label="Add files" icon={<IconUpload />} onClick={() => pickFiles(props.onFiles)} />
            <Button variant={lead ? "primary" : "secondary"} label="Python or SQL step" icon={<IconCode />} onClick={props.onNewNode} />
            <Button label="Connect a data source" icon={<IconLayers />} onClick={props.onSources} />
          </HStack>
          {lead && <Button size="sm" variant="ghost" label="Turn on the agent to build it for you" onClick={props.onOpenAgent} />}
        </VStack>
      </VStack>
    </section>
  );
}

const styles = stylex.create({
  // Scrolls where the window is short: `margin: auto` centres what fits and never cuts the top off what doesn't.
  frame: {
    display: "flex",
    minWidth: 0,
    minHeight: 0,
    overflow: "auto",
    paddingBlock: spacingVars["--spacing-6"],
    paddingInline: spacingVars["--spacing-4"],
    backgroundColor: colorVars["--color-background-body"],
  },
  middle: { margin: "auto", width: "100%", maxWidth: "560px" },
});
