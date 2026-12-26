import { useState, type ReactNode } from "react";
import * as stylex from "@stylexjs/stylex";
import { Banner } from "@astryxdesign/core/Banner";
import { Button } from "@astryxdesign/core/Button";
import { Card } from "@astryxdesign/core/Card";
import { Code } from "@astryxdesign/core/Code";
import { HStack } from "@astryxdesign/core/HStack";
import { Link } from "@astryxdesign/core/Link";
import { List, ListItem } from "@astryxdesign/core/List";
import { Text } from "@astryxdesign/core/Text";
import { TextInput } from "@astryxdesign/core/TextInput";
import { VStack } from "@astryxdesign/core/VStack";
import { api } from "./api";
import { answeredText, type AskedChoice, type AskedRequest, type AskedSecret, type AskedState } from "./chat";
import { ChangeDescription } from "./EnvDialog";
import { ago } from "./util";

/** A question from the agent with answers to click: a click is the reply. `reply`: the message that followed it. */
export function ChoiceCard({ asked, reply, isDisabled, onReply }: {
  asked: AskedChoice;
  reply?: string;
  isDisabled: boolean;
  onReply: (text: string) => void;
}) {
  const open = reply === undefined;
  return (
    <Card padding={3} width="100%">
      <VStack gap={2}>
        <Text weight="medium">{asked.question}</Text>
        <List density="compact" hasDividers>
          {asked.options.map((o) => (
            <ListItem
              key={o}
              label={<Text color={open || o === reply ? "primary" : "secondary"} wordBreak="break-word">{o}</Text>}
              isSelected={o === reply}
              isDisabled={open && isDisabled}
              onClick={open ? () => onReply(o) : undefined}
            />
          ))}
        </List>
        {open && (
          <Text type="supporting" color="secondary">
            Or write your own answer below
          </Text>
        )}
      </VStack>
    </Card>
  );
}

const titleOf = (a: AskedRequest): ReactNode =>
  a.kind === "env" ? <>Change <Code>{a.name}</Code></> : a.kind === "secret" ? <>Set the secret <Code>{a.name}</Code></> : <>Install <Code>{a.name}</Code></>;

/**
 * A request of the agent's that waits for a person, answered where it was
 * made: the same one the Settings page lists, so an answer in either place
 * is seen in both (`state`, from asked.ts).
 */
export function RequestCard({ asked, state, error, onAnswer, canEdit = true, locked = false }: {
  asked: AskedRequest;
  /** Undefined until it is known. */
  state?: AskedState;
  /** Why it could not be read. */
  error: string | null;
  /** The person has answered here, with a yes or a no. */
  onAnswer: (approves: boolean) => Promise<void>;
  /** Whether packages and environment variables may be changed here (false on a locked project). */
  canEdit?: boolean;
  locked?: boolean;
}) {
  const [busy, setBusy] = useState<"yes" | "no" | null>(null);
  const [failed, setFailed] = useState<string | null>(null);
  const waiting = state?.status === "waiting";
  const answer = async (approves: boolean, call: () => Promise<unknown>) => {
    setBusy(approves ? "yes" : "no");
    setFailed(null);
    try {
      await call();
      await onAnswer(approves);
    } catch (e) {
      setFailed((e as Error).message);
    } finally {
      setBusy(null);
    }
  };
  const no = () => {
    if (asked.kind === "env") return api.declineEnvChange(asked.name);
    return asked.kind === "secret" ? api.dismissEnvRequest(asked.name) : api.packagesDismiss(asked.request);
  };
  const decline = (
    <Button
      size="sm"
      variant="ghost"
      label={asked.kind === "env" ? "Decline" : "Dismiss"}
      isDisabled={busy !== null}
      isLoading={busy === "no"}
      onClick={() => void answer(false, no)}
    />
  );
  return (
    <Card padding={3} width="100%">
      <VStack gap={2}>
        <Text weight="medium" wordBreak="break-word">{titleOf(asked)}</Text>
        {asked.kind === "env" ? (
          <ChangeDescription
            waiting={waiting}
            change={{ ...asked, current: waiting && state.current !== undefined ? state.current : asked.current, source: waiting ? state.source : undefined }}
          />
        ) : (
          asked.reason && <Text type="supporting" color="secondary">{asked.reason}</Text>
        )}
        {!waiting ? (
          (state || error) && (
            <Text type="supporting" color="secondary" role="status">
              {state ? answeredText(asked, state, ago) : `Couldn't read whether this still waits: ${error}`}
            </Text>
          )
        ) : !canEdit ? (
          <Text type="supporting" color="secondary" role="status">
            {locked
              ? "This project's code is managed elsewhere, so packages and environment variables can't be changed here."
              : "You can't change this project's packages or environment variables."}
          </Text>
        ) : asked.kind === "secret" ? (
          <SecretForm asked={asked} busy={busy} onSave={(value) => void answer(true, () => api.setEnv(asked.name, { value, secret: true }))} decline={decline} />
        ) : (
          <HStack gap={1}>
            <Button
              size="sm"
              label={asked.kind === "env" ? "Approve" : "Install"}
              isDisabled={busy !== null}
              isLoading={busy === "yes"}
              onClick={() =>
                void answer(true, () => (asked.kind === "env" ? api.approveEnvChange(asked.name, asked.value) : api.packagesApprove(asked.request)))
              }
            />
            {decline}
          </HStack>
        )}
        {failed && <Banner status="error" title="That didn't work" description={<Text type="supporting" xstyle={styles.log}>{failed}</Text>} />}
      </VStack>
    </Card>
  );
}

/** Where a secret's value is typed: it goes to the project's variables, never into the conversation. */
function SecretForm({ asked, busy, onSave, decline }: { asked: AskedSecret; busy: "yes" | "no" | null; onSave: (value: string) => void; decline: ReactNode }) {
  const [value, setValue] = useState("");
  const canSave = busy === null && value.trim() !== "";
  return (
    <VStack gap={2}>
      <TextInput
        type="password"
        size="sm"
        label={`Value of ${asked.name}`}
        description="Stored encrypted. The agent never sees it."
        autoComplete="new-password"
        value={value}
        onChange={setValue}
        onEnter={() => canSave && onSave(value)}
        isDisabled={busy !== null}
      />
      <HStack gap={1}>
        <Button size="sm" label="Save" isDisabled={!canSave} isLoading={busy === "yes"} onClick={() => onSave(value)} />
        {decline}
      </HStack>
      <Text type="supporting" color="secondary">
        {asked.integration ? `The hub's ${asked.integration} connection can set it instead: Data, Connections & OAuth. ` : ""}
        <Link href={`${window.location.pathname}#env=${asked.name}`} type="supporting">
          Enter a key file or several lines in Settings
        </Link>
      </Text>
    </VStack>
  );
}

const styles = stylex.create({
  // uv's explanation keeps its lines.
  log: { whiteSpace: "pre-wrap", overflowWrap: "anywhere" },
});
