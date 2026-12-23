import { useEffect, useState } from "react";
import { Banner } from "@astryxdesign/core/Banner";
import { Button } from "@astryxdesign/core/Button";
import { Center } from "@astryxdesign/core/Center";
import { List, ListItem } from "@astryxdesign/core/List";
import { Selector } from "@astryxdesign/core/Selector";
import { Spinner } from "@astryxdesign/core/Spinner";
import { Text } from "@astryxdesign/core/Text";
import { TextInput } from "@astryxdesign/core/TextInput";
import { VStack } from "@astryxdesign/core/VStack";
import { hubApi, PROJECT_ID, type ForkResult, type GeneralAccess, type HubListing } from "./api";
import { idFromName, toProjectId } from "./Hub";
import { useGeneratedIds } from "./HostLinks";
import { workbenchUrl } from "./hubUrls";
import { GENERAL_LABEL } from "./ShareDialog";
import { AppDialog } from "./ui/AppDialog";

/** The Group choice that is none. */
const NO_GROUP = "(none)";

const plural = (n: number, one: string) => `${n} ${one}${n === 1 ? "" : "s"}`;
/** "A", "A and B", "A, B and C". */
const list = (names: string[]) => (names.length < 2 ? names.join("") : `${names.slice(0, -1).join(", ")} and ${names.at(-1)}`);

/** What a copy still needs before it does what the original does, one line each; empty when nothing.
 * `group` is the original's group, whose variables the copy doesn't get either. `imported`: made from an
 * export, which carries no variable's value. */
export function forkNotes(r: Pick<ForkResult, "needs" | "paused" | "no_data">, group?: string, imported = false): string[] {
  const out: string[] = [];
  if (r.needs.length)
    out.push(
      imported
        ? `Set ${list(r.needs)} in Settings, under Environment: an export carries variables' names, not their values.`
        : `Set ${list(r.needs)} in Settings, under Environment: a copy doesn't take secrets` +
            (group ? `, or the variables the original gets from ${group}.` : "."),
    );
  if (r.paused.length)
    out.push(
      `${plural(r.paused.length, "schedule")} paused: ${r.paused.join(", ")}. ` +
        `Resume ${r.paused.length === 1 ? "it" : "them"} under Schedule when the copy should run on its own.`,
    );
  if (r.no_data.length)
    out.push(`No data yet for ${r.no_data.join(", ")}: it comes from someone's machine (a push or a runner), not from a run here.`);
  return out;
}

/**
 * Make a copy of a hub project (Hub.fork): its code, as a new project of the
 * person's own. Runs, outputs, secrets, its group and who it is shared with
 * stay with the original, and its schedules start paused. When the copy
 * needs something before it runs like the original, the dialog says what
 * before opening it.
 */
export function ForkDialog(props: { project: string; name: string; onClose: () => void }) {
  const [listing, setListing] = useState<HubListing | null>(null);
  const [name, setName] = useState(`Copy of ${props.name}`);
  const [id, setId] = useState("");
  const [idEdited, setIdEdited] = useState(false);
  const [access, setAccess] = useState<GeneralAccess | null>(null);
  const [group, setGroup] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [done, setDone] = useState<ForkResult | null>(null);

  useEffect(() => {
    hubApi
      .projects()
      .then((l) => {
        setListing(l);
        setAccess(l.sharing?.people ? l.sharing.default_access : null);
      })
      .catch((e) => setErr((e as Error).message));
  }, []);

  const people = !!listing?.sharing?.people;
  const groups = (listing?.groups ?? []).filter((g) => g.access !== "viewer");
  const taken = listing?.projects.map((p) => p.id) ?? [];
  const sourceGroup = listing?.projects.find((p) => p.id === props.project)?.group?.name;
  // EXUVIA_PROJECT_IDS=generated: the server picks the copy's id, so this asks for a name only.
  const generated = useGeneratedIds();
  const finalId = idEdited ? id : idFromName(name);
  const ready = generated ? !!name.trim() : !!finalId;
  const problem = generated || !finalId
    ? null
    : !PROJECT_ID.test(finalId)
      ? "Ids are up to 64 letters, digits, - or _, starting with a letter or digit."
      : taken.includes(finalId)
        ? `There is already a project ${finalId}.`
        : null;

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!ready || problem || busy || !listing) return;
    setErr(null);
    setBusy(true);
    try {
      const r = await hubApi.fork(props.project, {
        id: generated ? undefined : finalId,
        name: name.trim() || undefined,
        access: access ?? undefined,
        group: group || undefined,
      });
      if (forkNotes(r, sourceGroup).length) {
        setBusy(false);
        setDone(r);
      } else location.assign(workbenchUrl(r.id));
    } catch (e) {
      setBusy(false);
      setErr((e as Error).message);
    }
  };

  if (done)
    return (
      <AppDialog
        title={`${done.name} is ready`}
        subtitle="Before it runs like the original"
        onClose={props.onClose}
        footer={
          <>
            <Button variant="ghost" label="Stay here" onClick={props.onClose} />
            <Button variant="primary" label="Open the copy" onClick={() => location.assign(workbenchUrl(done.id))} />
          </>
        }
      >
        <List hasDividers>
          {forkNotes(done, sourceGroup).map((note) => (
            <ListItem key={note} label={<Text>{note}</Text>} />
          ))}
        </List>
      </AppDialog>
    );

  return (
    <AppDialog
      title="Make a copy"
      subtitle="Its code, as a project of your own to change"
      onClose={props.onClose}
      onSubmit={submit}
      footer={(formId) => (
        <>
          <Button variant="ghost" label="Cancel" onClick={props.onClose} />
          <Button
            type="submit"
            form={formId}
            variant="primary"
            label="Copy and open"
            isDisabled={!listing || !ready || !!problem || busy}
          />
        </>
      )}
    >
      {!listing && !err ? (
        <Center padding={6}>
          <Spinner label="Loading…" />
        </Center>
      ) : (
        <VStack gap={4}>
          <Text type="supporting" color="secondary">
            The nodes, helpers, views, documents and settings come along. Runs and outputs, secrets, its group and who it
            is shared with stay with {props.name}, and its schedules start paused.
          </Text>
          <TextInput label="Name" hasAutoFocus value={name} onChange={setName} />
          {!generated && <TextInput
            label="Id"
            description="In its URL: /p/<id>/"
            value={finalId}
            hasSpellCheck={false}
            autoCapitalize="off"
            status={problem ? { type: "error", message: problem } : undefined}
            onChange={(v) => {
              setIdEdited(true);
              setId(toProjectId(v));
            }}
          />}
          {people && access && (
            <Selector
              label="Who else can open it"
              value={access}
              onChange={(g) => g && setAccess(g as GeneralAccess)}
              options={(Object.keys(GENERAL_LABEL) as GeneralAccess[]).map((g) => ({
                value: g,
                label: g === "private" ? "Only me, and people I share it with" : GENERAL_LABEL[g],
              }))}
            />
          )}
          {groups.length > 0 && (
            <Selector
              label="Group"
              value={group || NO_GROUP}
              onChange={(g) => setGroup(!g || g === NO_GROUP ? "" : g)}
              description={group ? "Its runs get the group's variables and secrets, and the group's people their role on it." : undefined}
              options={[{ value: NO_GROUP, label: "No group" }, ...groups.map((g) => ({ value: g.id, label: g.name }))]}
            />
          )}
          {err && <Banner role="alert" status="error" title={err} />}
        </VStack>
      )}
    </AppDialog>
  );
}
