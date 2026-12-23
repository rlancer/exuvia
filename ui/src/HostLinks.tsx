import { useState } from "react";
import { Banner } from "@astryxdesign/core/Banner";
import { Button } from "@astryxdesign/core/Button";
import { Code } from "@astryxdesign/core/Code";
import { HStack } from "@astryxdesign/core/HStack";
import { List, ListItem } from "@astryxdesign/core/List";
import { Text } from "@astryxdesign/core/Text";
import { VStack } from "@astryxdesign/core/VStack";
import { useAccess } from "./Access";
import { hostActionHandoff, type HostLink } from "./api";
import { hostActionUrl } from "./host";
import { IconChevronLeft, IconPost } from "./icons";
import { failed } from "./toast";
import { AppDialog } from "./ui/AppDialog";
import type { Params } from "./views/protocol";
import { useMe } from "./useMe";

function randomTx(): string {
  const bytes = new Uint8Array(18);
  crypto.getRandomValues(bytes);
  let out = "";
  for (const b of bytes) out += b.toString(16).padStart(2, "0");
  return out;
}

/**
 * Back to the app that hosts this server (EXUVIA_HOME_URL), at the start of
 * the app bar's right-hand group. Nothing where no app hosts it.
 */
export function HostHome(props: { isIconOnly?: boolean }) {
  const home = useMe()?.host?.home;
  if (!home) return null;
  return (
    <Button
      variant="ghost"
      label={home.label}
      icon={<IconChevronLeft />}
      isIconOnly={props.isIconOnly}
      tooltip={`Back to ${home.label}`}
      href={home.url}
    />
  );
}

/**
 * The hosting app's actions on the project (EXUVIA_ACTIONS), in the app
 * bar beside Share: ordinary links open the host page directly, while
 * handoff actions (#587) ask for explicit user confirmation first.
 */
export function HostActions(props: { project: string; params: Params; isIconOnly?: boolean }) {
  const me = useMe();
  const { canEdit, access } = useAccess();
  const actions = me?.host?.actions ?? [];
  const [confirming, setConfirming] = useState<HostLink | null>(null);
  const [busy, setBusy] = useState(false);

  const canConfirm = Boolean(canEdit && me?.user?.uid);

  const proceed = async () => {
    if (!confirming) return;
    setBusy(true);
    try {
      const res = await hostActionHandoff(props.project, confirming.label, randomTx());
      setConfirming(null);
      window.location.assign(res.redirect_url);
    } catch (e) {
      failed(`Couldn't start ${confirming.label}`)(e);
    } finally {
      setBusy(false);
    }
  };

  return (
    <>
      {actions.map((a) =>
        a.handoff ? (
          <Button
            key={a.label}
            label={a.label}
            icon={<IconPost />}
            isIconOnly={props.isIconOnly}
            tooltip={a.description ?? a.label}
            onClick={() => setConfirming(a)}
          />
        ) : (
          <Button
            key={a.label}
            label={a.label}
            icon={<IconPost />}
            isIconOnly={props.isIconOnly}
            tooltip={a.description ?? a.label}
            href={hostActionUrl(a.url, props.project, props.params)}
          />
        ),
      )}

      {confirming?.handoff && (
        <AppDialog
          title={confirming.label}
          subtitle="Confirm sharing a single-use project identity handoff with this external service."
          width={520}
          onClose={() => {
            if (!busy) setConfirming(null);
          }}
          footer={
            <HStack gap={2}>
              <Button variant="ghost" label="Cancel" isDisabled={busy} onClick={() => setConfirming(null)} />
              <Button
                variant="primary"
                label={`Continue to ${confirming.handoff.origin}`}
                isDisabled={busy || !canConfirm}
                isLoading={busy}
                onClick={() => void proceed()}
              />
            </HStack>
          }
        >
          <VStack gap={4}>
            {!canConfirm && (
              <Banner
                status="warning"
                title="Editor sign-in required"
                description="Sign in with editor access on this project to confirm a project identity handoff."
              />
            )}
            <List density="compact" hasDividers>
              <ListItem label="Destination" description={<Code>{confirming.handoff.origin}</Code>} />
              <ListItem label="Callback" description={<Code>{confirming.handoff.callback}</Code>} />
              <ListItem
                label="Signed-in user"
                description={
                  me?.user
                    ? `${me.user.user ?? me.user.id}${me.user.email ? ` (${me.user.email})` : ""}`
                    : "Not signed in"
                }
              />
              <ListItem
                label="Project"
                description={
                  <HStack gap={2} vAlign="center">
                    <Code>{props.project}</Code>
                    {access?.project_instance && (
                      <Text type="supporting" color="secondary">
                        instance <Code>{access.project_instance.slice(0, 12)}</Code>
                      </Text>
                    )}
                  </HStack>
                }
              />
              <ListItem label="Requested action" description={<Code>{confirming.handoff.action}</Code>} />
            </List>
            <Banner
              status="info"
              title="Single-use handoff"
              description="Continuing sends a short-lived, single-use code bound to your account and this project instance. Your hub session cookie and provider credentials are never shared between apps."
            />
          </VStack>
        </AppDialog>
      )}
    </>
  );
}

/** Whether the server picks new projects' ids (EXUVIA_PROJECT_IDS=generated): the dialogs then ask for a name only. */
export function useGeneratedIds(): boolean {
  return useMe()?.host?.project_ids === "generated";
}
