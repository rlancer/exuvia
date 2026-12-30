import { createContext, useContext, useEffect, useState, useSyncExternalStore, type ReactNode } from "react";
import * as stylex from "@stylexjs/stylex";
import { colorVars, sizeVars, spacingVars } from "@astryxdesign/core/theme/tokens.stylex";
import { AlertDialog } from "@astryxdesign/core/AlertDialog";
import { Banner } from "@astryxdesign/core/Banner";
import { Button } from "@astryxdesign/core/Button";
import { Card } from "@astryxdesign/core/Card";
import { DropdownMenu } from "@astryxdesign/core/DropdownMenu";
import { Heading } from "@astryxdesign/core/Heading";
import { HStack } from "@astryxdesign/core/HStack";
import { Selector } from "@astryxdesign/core/Selector";
import { Text } from "@astryxdesign/core/Text";
import { TextArea } from "@astryxdesign/core/TextArea";
import { useToast } from "@astryxdesign/core/Toast";
import { VStack } from "@astryxdesign/core/VStack";
import { HUB_PROJECT, sharingApi, type Access, type ProjectLock, type Role, type ViewerOption } from "./api";
import { HUB_HOME } from "./appHost";
import { Mark } from "./Brand";
import { adminProjects, workbenchUrl } from "./hubUrls";
import { setRunGate } from "./runGate";
import { notifyError } from "./toast";
import { AppDialog } from "./ui/AppDialog";

/**
 * What this page may do in its project (exuvia/sharing.py). A viewer reads
 * everything but changes nothing: the workbench hides what would change the
 * project, and the server turns such requests away regardless.
 */
export interface AccessState {
  role: Role;
  /** App-scoped reader access: limited to specific approved published app(s), never workbench. */
  isAppReader: boolean;
  /** Change the project's code and settings: an editor, unless its code is managed elsewhere (`locked`). */
  canEdit: boolean;
  /** Run its nodes (and stop and backfill them): an editor, locked project or not. */
  canRun: boolean;
  /** Run what a view offers (`run` in its `actions`): an editor, and a viewer where the owner lets viewers. */
  canRunViews: boolean;
  /** Talk to the agent, which only reads for a viewer: an editor, and a viewer where the owner lets viewers. */
  canChat: boolean;
  canManage: boolean;
  /** Its code is managed outside the hub (exuvia/locks.py), or null. */
  locked: ProjectLock | null;
  access: Access | null;
}

export const FULL_ACCESS: AccessState = {
  role: "owner",
  isAppReader: false,
  canEdit: true,
  canRun: true,
  canRunViews: true,
  canChat: true,
  canManage: true,
  locked: null,
  access: null,
};

export const AccessContext = createContext<AccessState>(FULL_ACCESS);

export const useAccess = () => useContext(AccessContext);

export function accessState(a: Access | null): AccessState {
  const rawRole = a?.role;
  const isAppReader = rawRole === "app_reader";
  const role: Role = isAppReader ? "viewer" : (rawRole ?? "owner");
  const locked = a?.locked ?? null;
  const canRun = !isAppReader && role !== "viewer";
  const may = (o: ViewerOption) => canRun || (!isAppReader && !!a?.may?.[o]);
  return { role, isAppReader, canEdit: canRun && !locked, canRun, canRunViews: may("run"), canChat: may("chat"), canManage: !isAppReader && role === "owner", locked, access: a };
}

/**
 * What the agent UI offers for this access state (exuvia/locks.py).
 * A viewer gets the chat alone, and only where the owner lets viewers chat
 * and there is a model to answer; an editor on a locked project gets the
 * tab, the command menu and natural-language table filters, while
 * code-editing affordances ("Fix with AI", approving package/env requests)
 * stay gated on `canEdit`.
 */
export function agentAccess(a: Pick<AccessState, "canEdit" | "canRun" | "canChat">, aiOn: boolean) {
  return {
    /** Side panel Agent tab and SideRail button. */
    tab: a.canRun || (a.canChat && aiOn),
    /** Command menu Agent / Ask the agent. */
    ask: a.canChat && aiOn,
    /** Natural-language table filters (`POST /nodes/{n}/filter`). */
    filter: a.canRun && aiOn,
    /** Code-changing AI actions such as Inspector's "Fix with AI". */
    edit: a.canEdit && aiOn,
  };
}

/** Side panel tab to display: falls back from "agent" to "files" when this user has no Agent tab. */
export function sideTabFor<T extends string>(kept: T, hasAgent: boolean): T | "files" {
  return !hasAgent && kept === "agent" ? "files" : kept;
}

/**
 * Around a project's page: when the project asks to confirm each run (its
 * lock's `run_confirm`), every run started from the page waits for a yes in
 * this dialog (runGate.ts).
 */
export function RunConfirm(props: { children: ReactNode }) {
  const { locked, access } = useAccess();
  const text = locked?.run_confirm ?? access?.run_confirm ?? null;
  const [answer, setAnswer] = useState<((ok: boolean) => void) | null>(null);
  useEffect(() => {
    if (!text) return;
    setRunGate(() => new Promise<boolean>((resolve) => setAnswer(() => resolve)));
    return () => setRunGate(null);
  }, [text]);
  const done = (ok: boolean) => {
    answer?.(ok);
    setAnswer(null);
  };
  return (
    <>
      {props.children}
      {text && (
        <AlertDialog
          isOpen={answer !== null}
          onOpenChange={(open) => !open && done(false)}
          title="Start this run?"
          description={text}
          actionLabel="Start run"
          onAction={() => done(true)}
        />
      )}
    </>
  );
}

/** Over the workbench of a project an admin opened from the admin page: that they are in it as an admin, whose it is, and the way out. */
export function AdminBanner() {
  const { access } = useAccess();
  if (access?.admin !== "on") return null;
  return (
    <div {...stylex.props(styles.strip, styles.asAdmin)} role="status">
      <Text xstyle={styles.words}>
        <Text weight="semibold">You're here as an admin.</Text>{" "}
        {`${access.owner ? `This is ${access.owner.name}'s project` : "Nobody owns this project"}, and you can change anything in it.`}
      </Text>
      <Button size="sm" label="Leave admin access" tooltip="Go back to what you can see and do here without it" href={`${workbenchUrl(HUB_PROJECT!)}?admin=0`} />
    </div>
  );
}

const ownerName = (a: Access | null) => a?.owner?.name ?? "its owner";

type Wanted = ViewerOption | "editor";

/** What a viewer can ask the owner for, and what each lets them do. */
const WANTED: { value: Wanted; label: string; description: string }[] = [
  { value: "run", label: "Run what views offer", description: "Use the run buttons of this project's views" },
  { value: "chat", label: "Chat with the agent", description: "Ask about the data and the code; it changes nothing" },
  { value: "editor", label: "Edit access", description: "Change code and run any node" },
];

/** What of WANTED this person has neither got nor asked for, and what they asked for. `aiOn`: there is an agent to chat with. */
export function askable(a: AccessState, aiOn: boolean): { open: Wanted[]; asked: Wanted[] } {
  if (!a.access?.can_request || a.isAppReader || a.role !== "viewer") return { open: [], asked: [] };
  const asked: Wanted[] = [...(a.access.requested_options ?? []), ...(a.access.requested ? (["editor"] as const) : [])];
  const offered = WANTED.map((w) => w.value).filter((w) => (w === "run" ? !a.canRunViews : w === "chat" ? !a.canChat && aiOn : true));
  return { open: offered.filter((w) => !asked.includes(w)), asked: offered.filter((w) => asked.includes(w)) };
}

// What was asked for since the page opened: the menu, the Ask button and a view's own chat all show it.
let sent: readonly Wanted[] = [];
const sentListeners = new Set<() => void>();
const onSent = (l: () => void) => {
  sentListeners.add(l);
  return () => void sentListeners.delete(l);
};

/** `askable` for who is looking, with what they asked for on this page, and the way to ask the owner; it resolves with whether that was sent. */
function useAskable(aiOn: boolean) {
  const state = useAccess();
  const showToast = useToast();
  const now = useSyncExternalStore(onSent, () => sent);
  const { open, asked } = askable(state, aiOn);
  const ask = async (what: Wanted): Promise<boolean> => {
    try {
      await (what === "editor" ? sharingApi.request(HUB_PROJECT!, { role: "editor" }) : sharingApi.requestOption(HUB_PROJECT!, what));
    } catch (e) {
      notifyError("Couldn't send the request", e);
      return false;
    }
    sent = [...sent, what];
    sentListeners.forEach((l) => l());
    void showToast({ body: `Request sent to ${ownerName(state.access)}.`, type: "info", isAutoHide: true, autoHideDuration: 4000 });
    return true;
  };
  return { open: open.filter((w) => !now.includes(w)), asked: [...asked, ...open.filter((w) => now.includes(w))], ask };
}

/** Where someone who can't chat with the agent stands: they can ask the owner (`open`), have asked (`sent`), or neither (null). */
export function useChatRequest(aiOn: boolean): "open" | "sent" | null {
  const { open, asked } = useAskable(aiOn);
  return open.includes("chat") ? "open" : asked.includes("chat") ? "sent" : null;
}

/** What Ask opens for a viewer the owner has not let chat: what it takes, and a button that asks the owner for it. */
export function ChatRequest(props: { onClose: () => void }) {
  const { access } = useAccess();
  const { asked, ask } = useAskable(true);
  const [busy, setBusy] = useState(false);
  const isSent = asked.includes("chat");
  const owner = access?.owner?.name ?? "The project's owner";
  return (
    <AppDialog
      title="Chat with the agent"
      width={440}
      onClose={props.onClose}
      footer={
        isSent ? (
          <Button label="Close" onClick={props.onClose} />
        ) : (
          <>
            <Button variant="ghost" label="Cancel" onClick={props.onClose} />
            <Button
              variant="primary"
              label="Send request"
              isDisabled={busy}
              onClick={async () => {
                setBusy(true);
                if (await ask("chat")) props.onClose();
                else setBusy(false);
              }}
            />
          </>
        )
      }
    >
      <Text>
        {isSent
          ? `You asked ${ownerName(access)} to let viewers chat. Once they have, reload this page to start.`
          : `${owner} hasn't let viewers of this project chat with the agent. You can ask them to. The agent answers questions about the data and the code, and changes nothing.`}
      </Text>
    </AppDialog>
  );
}

/** For a viewer: a menu of what they can ask the project's owner for, and what they have asked for. Nothing for anyone else. */
export function RequestAccess(props: { aiOn: boolean }) {
  const { access } = useAccess();
  const { open, asked, ask } = useAskable(props.aiOn);
  if (!open.length && !asked.length) return null;
  return (
    <DropdownMenu
      button={{ label: "Request access", size: "sm", variant: "secondary" }}
      alignment="end"
      menuWidth={280}
      items={WANTED.filter((w) => open.includes(w.value) || asked.includes(w.value)).map((w) => {
        const isAsked = asked.includes(w.value);
        return {
          id: w.value,
          label: w.label,
          description: isAsked ? `Requested from ${ownerName(access)}` : w.description,
          isDisabled: isAsked,
          onClick: () => void ask(w.value),
        };
      })}
    />
  );
}

/** What a viewer can do here, for the strip that says they can't change it. */
function viewerCan(a: AccessState, aiOn: boolean): string {
  const tables = a.access?.tables;
  const can = ["look at this project"];
  if (a.canRunViews) can.push("run what its views offer");
  if (a.canChat && aiOn) can.push("chat with the agent");
  if (tables?.length) can.push(`fill in ${tables.join(", ")}`);
  const said = can.length > 1 ? `${can.slice(0, -1).join(", ")} and ${can.at(-1)}` : can[0];
  return tables?.length ? `You can ${said}.` : `You can ${said}${can.length > 1 ? "," : ""} but not change it.`;
}

/**
 * A strip under the top bar: this page can only look, and how to get more.
 * It is a row of the workbench's grid, between the app bar and the workspace.
 */
export function ViewOnlyBanner(props: { aiOn: boolean }) {
  const state = useAccess();
  const { access, locked, canRun } = state;
  if (!access) return null;
  if (locked) {
    return (
      <div {...stylex.props(styles.strip)} role="status">
        <Text xstyle={styles.words}>
          <Text weight="semibold">Code managed elsewhere.</Text>{" "}
          {`This project's code comes from ${locked.source}, so it can't be edited here: change it at its source. `}
          {canRun ? "You can read everything and run its nodes." : viewerCan(state, props.aiOn)}
        </Text>
        <RequestAccess aiOn={props.aiOn} />
      </div>
    );
  }
  return (
    <div {...stylex.props(styles.strip)} role="status">
      <Text xstyle={styles.words}>
        <Text weight="semibold">View only.</Text>{" "}
        {access.link
          ? "You opened this project with a share link: you can look at its graph, data and views, but not change them."
          : viewerCan(state, props.aiOn)}
      </Text>
      <RequestAccess aiOn={props.aiOn} />
      {access.admin === "off" && <Button size="sm" variant="ghost" label="Find it in Admin" href={adminProjects(HUB_PROJECT!)} />}
    </div>
  );
}

/** What can be asked for, and what each lets you do. */
const ASK: { value: Role; label: string; description: string }[] = [
  { value: "viewer", label: "View access", description: "Read its code, data and views" },
  { value: "editor", label: "Edit access", description: "Also change code and run nodes" },
];

/** The page for a project this person can't open: who to ask, and a button to ask. */
export function NoAccess(props: { access: Access | null; error?: string }) {
  const a = props.access;
  const [role, setRole] = useState<Role>("viewer");
  const [message, setMessage] = useState("");
  const [sent, setSent] = useState(!!a?.requested);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const canAsk = !!a?.can_request && !sent;

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!canAsk || busy) return;
    setBusy(true);
    setErr(null);
    try {
      await sharingApi.request(HUB_PROJECT!, { role, message: message.trim() || undefined });
      setSent(true);
    } catch (e) {
      setErr((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <main {...stylex.props(styles.page)}>
      <Card width="100%" maxWidth={460} padding={6} elevation="low">
        <form onSubmit={submit}>
          <VStack gap={4}>
            <VStack gap={2} hAlign="center">
              <Mark size={40} />
              <Heading level={2} accessibilityLevel={1} justify="center">
                You need access
              </Heading>
              <Text color="secondary" justify="center">
                {props.error ??
                  (a?.user
                    ? `You're signed in as ${a.user.id}, and project ${HUB_PROJECT} isn't shared with you.`
                    : `Project ${HUB_PROJECT} isn't shared with you.`)}
              </Text>
            </VStack>
            {canAsk && (
              <>
                <Selector label="Ask for" value={role} options={ASK} onChange={(r) => r && setRole(r as Role)} />
                <TextArea label="Message" isOptional rows={3} maxLength={500} value={message} onChange={setMessage} placeholder="What you need it for" />
              </>
            )}
            {sent && <Banner role="status" status="success" title="Request sent" description="The owner sees it in the project's Share dialog." />}
            {err && <Banner role="alert" status="error" title={err} />}
            <HStack gap={2} hAlign="end">
              <Button variant={canAsk ? "ghost" : "secondary"} href={HUB_HOME} label="All projects" />
              {a?.admin === "off" && <Button href={adminProjects(HUB_PROJECT!)} label="Find it in Admin" />}
              {canAsk && <Button type="submit" variant="primary" label="Request access" isDisabled={busy} />}
            </HStack>
          </VStack>
        </form>
      </Card>
    </main>
  );
}

const COMPACT = "@media (max-width: 900px)";

const styles = stylex.create({
  // On the accent's soft ground, with the app bar's own side padding so the two line up.
  strip: {
    display: "flex",
    flexWrap: "wrap",
    alignItems: "center",
    columnGap: spacingVars["--spacing-3"],
    rowGap: spacingVars["--spacing-1"],
    minWidth: 0,
    // As tall with the button as without it.
    minHeight: sizeVars["--size-element-lg"],
    paddingBlock: spacingVars["--spacing-1"],
    paddingInline: { default: spacingVars["--spacing-4"], [COMPACT]: spacingVars["--spacing-2"] },
    backgroundColor: colorVars["--color-accent-muted"],
    borderBottomWidth: "1px",
    borderBottomStyle: "solid",
    borderBottomColor: colorVars["--color-border"],
  },
  // Unlike the view-only strip's: this one can change someone else's project.
  asAdmin: { backgroundColor: colorVars["--color-warning-muted"] },
  words: { flexGrow: 1, flexShrink: 1, flexBasis: "240px", minWidth: 0 },
  // The whole page: one card in the middle of it.
  page: {
    boxSizing: "border-box",
    display: "grid",
    placeItems: "center",
    minHeight: "100dvh",
    padding: spacingVars["--spacing-4"],
  },
});
