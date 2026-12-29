import { useCallback, useEffect, useMemo, useState } from "react";
import * as stylex from "@stylexjs/stylex";
import { AlertDialog } from "@astryxdesign/core/AlertDialog";
import { Avatar } from "@astryxdesign/core/Avatar";
import { Badge } from "@astryxdesign/core/Badge";
import { Banner } from "@astryxdesign/core/Banner";
import { Button } from "@astryxdesign/core/Button";
import { Center } from "@astryxdesign/core/Center";
import { CheckboxInput } from "@astryxdesign/core/CheckboxInput";
import { Collapsible } from "@astryxdesign/core/Collapsible";
import { Heading } from "@astryxdesign/core/Heading";
import { HStack } from "@astryxdesign/core/HStack";
import { List, ListItem } from "@astryxdesign/core/List";
import { MoreMenu } from "@astryxdesign/core/MoreMenu";
import { Selector } from "@astryxdesign/core/Selector";
import { Spinner } from "@astryxdesign/core/Spinner";
import { Switch } from "@astryxdesign/core/Switch";
import { Text } from "@astryxdesign/core/Text";
import { TextArea } from "@astryxdesign/core/TextArea";
import { TextInput } from "@astryxdesign/core/TextInput";
import { Typeahead, TypeaheadItem } from "@astryxdesign/core/Typeahead";
import type { SearchableItem, SearchSource } from "@astryxdesign/core/Typeahead";
import { VStack } from "@astryxdesign/core/VStack";
import {
  appsApi,
  sharingApi,
  type AppAccessSummary,
  type AppAddresses,
  type GeneralAccess,
  type Member,
  type Person,
  type PublishersSummary,
  type Role,
  type Sharing,
  type TableEditors,
  type ViewerOption,
} from "./api";
import { HUB_HOME } from "./appHost";
import { appUrl, linkOnAppHost, linkToApp } from "./appMode";
import { Code } from "./Code";
import { tableUrl } from "./hubUrls";
import { AppDialog } from "./ui/AppDialog";
import { CopyButton } from "./ui/CopyButton";
import { ago } from "./util";

export const GENERAL_LABEL: Record<GeneralAccess, string> = {
  private: "Only people added here",
  view: "Everyone signed in can view",
  edit: "Everyone signed in can edit",
};

const GENERAL_HINT: Record<GeneralAccess, string> = {
  private: "Nobody else on the hub can open it",
  view: "They read its code, data and views",
  edit: "They also change code and run nodes",
};

export const ROLE_LABEL: Record<Role, string> = { viewer: "Viewer", editor: "Editor", owner: "Owner" };
const ROLES = [
  { value: "viewer", label: "Viewer", description: "Reads the code, data and views" },
  { value: "editor", label: "Editor", description: "Also changes code and runs nodes" },
];

/** What the owner can let viewers do besides look, both off until then (exuvia/sharing.py VIEWER_OPTIONS). */
const VIEWER_OPTIONS: { value: ViewerOption; label: string; description: string; asked: string; allow: string }[] = [
  {
    value: "run",
    label: "Run what views offer",
    description: "The run buttons of views that have them: the nodes the view reads, and what those need that is out of date",
    asked: "Asked to run what views offer",
    allow: "Let viewers run",
  },
  {
    value: "chat",
    label: "Chat with the agent",
    description: "It reads this project for them and changes nothing. Their chats use this hub's model account",
    asked: "Asked to chat with the agent",
    allow: "Let viewers chat",
  },
];

const EXPIRY: { label: string; days: number | null }[] = [
  { label: "Never expires", days: null },
  { label: "Expires in 1 day", days: 1 },
  { label: "Expires in 7 days", days: 7 },
  { label: "Expires in 30 days", days: 30 },
];

/** A view, as Share offers it to open as an app. */
type ViewRef = { name: string; title?: string | null; /** The editable tables people change in it. */ edits?: string[] };

const looksLikeEmail = (s: string) => /^[^\s@]+@[^\s@]+$/.test(s.trim());

const styles = stylex.create({
  grow: { flexGrow: 1, flexShrink: 1, flexBasis: "200px", minWidth: 0 },
  role: { flexShrink: 0 },
  expired: { opacity: 0.55 },
});

/**
 * Share a hub project, as its owner (or an admin) does: add people as viewers
 * or editors (by name, or by email for someone who hasn't signed in yet), set
 * what everyone else signed in gets, make read-only links, answer access
 * requests and hand the project to a new owner. Everyone else who can open
 * the project sees who has access and can take themselves off it.
 *
 * From the top: the one thing most people came to do (add someone), then who
 * is asking, who has access, what everyone else gets, who fills in a table,
 * the address of a view as an app, and links last.
 */
export function ShareDialog(props: {
  project: string;
  name?: string;
  self: string | null;
  /** The project's views, each of which opens as an app; the one shown now comes first. */
  views?: ViewRef[];
  view?: string;
  onClose: () => void;
  onChanged?: () => void;
}) {
  const { project, onChanged } = props;
  const [s, setS] = useState<Sharing | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [made, setMade] = useState<{ url: string; path: string; name: string } | null>(null);
  const [handOver, setHandOver] = useState<Member | null>(null);
  // The views' own addresses (`<name>.<domain>`), when the hub has an apps domain.
  const [apps, setApps] = useState<AppAddresses | null>(null);
  const hasViews = !!props.views?.length;

  // Those who can change every table anyway.
  const edits = useMemo(() => new Set([s?.owner?.id, ...(s?.people ?? []).filter((m) => m.role !== "viewer").map((m) => m.user.id)].filter((id): id is string => !!id)), [s]);

  const load = useCallback(() => sharingApi.get(project).then(setS).catch((e: Error) => setErr(e.message)), [project]);
  useEffect(() => {
    load();
  }, [load]);
  useEffect(() => {
    if (hasViews) appsApi.get(project).then(setApps, () => setApps(null));
  }, [project, hasViews]);

  /** Run a change; the answer is the new sharing (or a reason it failed). */
  const act = async (fn: () => Promise<Sharing | unknown>) => {
    setErr(null);
    setBusy(true);
    try {
      const r = await fn();
      if (r && typeof r === "object" && "project" in r) setS(r as Sharing);
      else await load();
      onChanged?.();
      return true;
    } catch (e) {
      setErr((e as Error).message);
      return false;
    } finally {
      setBusy(false);
    }
  };

  const manage = !!s?.can_manage;
  const leave = async (m: Member) => {
    setErr(null);
    try {
      const r = await sharingApi.unshare(project, m.principal);
      onChanged?.();
      if ("left" in r) location.assign(HUB_HOME);
      else setS(r);
    } catch (e) {
      setErr((e as Error).message);
    }
  };

  return (
    <>
      <AppDialog
        title="Share"
        subtitle={props.name || project}
        width={560}
        onClose={props.onClose}
        footer={<Button label="Done" onClick={props.onClose} />}
        footerNote={
          s && !manage ? (
            <Text type="supporting" color="secondary">
              You're {s.you === "editor" ? "an editor" : "a viewer"} here. Only the owner{s.owner ? ` (${s.owner.name})` : ""} or a hub admin changes
              who has access.
            </Text>
          ) : undefined
        }
      >
        <VStack gap={5}>
          {err && <Banner status="error" title={err} />}
          {!s ? (
            !err && (
              <Center>
                <Spinner aria-label="Loading who has access" />
              </Center>
            )
          ) : (
            <>
              {manage && s.people_enabled && (
                <AddPeople
                  busy={busy}
                  have={new Set([s.owner?.id, ...s.people.map((m) => m.user.id)].filter((x): x is string => !!x))}
                  onShare={(w) => act(() => sharingApi.share(project, w))}
                />
              )}

              {manage && !!(s.requests?.length || s.option_requests?.length) && (
                <VStack gap={2}>
                  <Heading level={3}>Asking for access</Heading>
                  <List hasDividers edge="flush">
                    {s.requests?.map((r) => (
                      <RequestRow
                        key={r.user_id}
                        person={r.user}
                        asked={r.role}
                        message={r.message}
                        at={r.created_at}
                        busy={busy}
                        onApprove={(role) => act(() => sharingApi.approve(project, r.user_id, role))}
                        onDismiss={() => act(() => sharingApi.dismiss(project, r.user_id))}
                      />
                    ))}
                    {s.option_requests?.map((r) => {
                      const option = VIEWER_OPTIONS.find((o) => o.value === r.option)!;
                      return (
                        <ListItem
                          key={`${r.user_id}:${r.option}`}
                          align="start"
                          startContent={<Avatar size="sm" name={r.user.name} tooltip={false} />}
                          label={r.user.name}
                          description={
                            <Text type="supporting" color="secondary">
                              {option.asked} {ago(r.created_at)}
                              {r.message ? `: “${r.message}”` : ""}
                            </Text>
                          }
                          endContent={
                            <HStack gap={1} vAlign="center">
                              <Button
                                size="sm"
                                variant="primary"
                                label={option.allow}
                                tooltip="Turns it on for everyone who can view this project"
                                isDisabled={busy}
                                onClick={() => void act(() => sharingApi.patch(project, { viewers: { [r.option]: true } }))}
                              />
                              <Button
                                size="sm"
                                variant="ghost"
                                label="Dismiss"
                                isDisabled={busy}
                                onClick={() => void act(() => sharingApi.dismissOption(project, r.user_id, r.option))}
                              />
                            </HStack>
                          }
                        />
                      );
                    })}
                  </List>
                </VStack>
              )}

              {s.people_enabled && (
                <VStack gap={2}>
                  <Heading level={3}>People with access</Heading>
                  <List hasDividers edge="flush">
                    <ListItem
                      startContent={<Avatar size="sm" name={s.owner?.name} tooltip={false} />}
                      label={s.owner ? `${s.owner.name}${s.owner.id === props.self ? " (you)" : ""}` : "No owner"}
                      description={s.owner ? (s.owner.email !== s.owner.name ? (s.owner.email ?? undefined) : undefined) : "Hub admins manage this project"}
                      endContent={<Text color="secondary">Owner</Text>}
                    />
                    {s.people.map((m) => {
                      const mine = m.kind === "user" && m.user.id === props.self;
                      return (
                        <ListItem
                          key={m.principal}
                          startContent={<Avatar size="sm" name={m.user.name} tooltip={false} />}
                          label={
                            <HStack gap={2} vAlign="center">
                              <Text maxLines={1}>
                                {m.user.name}
                                {mine ? " (you)" : ""}
                              </Text>
                              {m.pending && <Badge label="Invited" />}
                            </HStack>
                          }
                          description={
                            m.pending
                              ? "Takes effect when they first sign in with this email"
                              : m.user.email && m.user.email !== m.user.name
                                ? m.user.email
                                : undefined
                          }
                          endContent={
                            manage ? (
                              <HStack gap={1} vAlign="center">
                                <Selector
                                  label={`Role of ${m.user.name}`}
                                  isLabelHidden
                                  size="sm"
                                  variant="ghost"
                                  options={ROLES}
                                  value={m.role}
                                  isDisabled={busy}
                                  onChange={(role) =>
                                    role &&
                                    act(() =>
                                      sharingApi.share(project, {
                                        ...(m.kind === "user" ? { user: m.user.id! } : { email: m.user.email! }),
                                        role: role as Role,
                                      }),
                                    )
                                  }
                                />
                                <MoreMenu
                                  size="sm"
                                  label={`More for ${m.user.name}`}
                                  isDisabled={busy}
                                  alignment="end"
                                  items={[
                                    ...(m.kind === "user"
                                      ? [{ label: "Make owner", description: "You stay on as an editor", onClick: () => setHandOver(m) }]
                                      : []),
                                    { label: "Remove", variant: "destructive" as const, onClick: () => void act(() => sharingApi.unshare(project, m.principal)) },
                                  ]}
                                />
                              </HStack>
                            ) : (
                              <HStack gap={2} vAlign="center">
                                <Text color="secondary">{ROLE_LABEL[m.role]}</Text>
                                {mine && <Button size="sm" label="Leave" onClick={() => leave(m)} />}
                              </HStack>
                            )
                          }
                        />
                      );
                    })}
                  </List>
                </VStack>
              )}

              {s.people_enabled && (
                <VStack gap={2}>
                  <Heading level={3}>General access</Heading>
                  {manage ? (
                    <Selector
                      label="General access"
                      isLabelHidden
                      width="100%"
                      options={(Object.keys(GENERAL_LABEL) as GeneralAccess[]).map((g) => ({ value: g, label: GENERAL_LABEL[g], description: GENERAL_HINT[g] }))}
                      value={s.general}
                      isDisabled={busy}
                      onChange={(g) => g && act(() => sharingApi.patch(project, { general: g as GeneralAccess }))}
                    />
                  ) : (
                    <Text>{GENERAL_LABEL[s.general]}</Text>
                  )}
                  {s.default && (
                    <Text type="supporting" color="secondary">
                      The hub's default, since the project has no setting of its own yet.
                    </Text>
                  )}
                </VStack>
              )}

              {s.people_enabled && (manage || VIEWER_OPTIONS.some((o) => s.viewers[o.value])) && (
                <VStack gap={2}>
                  <Heading level={3}>Viewers can also</Heading>
                  {manage ? (
                    <>
                      {VIEWER_OPTIONS.map((o) => (
                        <Switch
                          key={o.value}
                          label={o.label}
                          description={o.description}
                          value={s.viewers[o.value]}
                          isDisabled={busy}
                          onChange={(on) => void act(() => sharingApi.patch(project, { viewers: { [o.value]: on } }))}
                        />
                      ))}
                      <Text type="supporting" color="secondary">
                        For people signed in who can view this project. Never for share links.
                      </Text>
                    </>
                  ) : (
                    VIEWER_OPTIONS.filter((o) => s.viewers[o.value]).map((o) => <Text key={o.value}>{o.label}</Text>)
                  )}
                </VStack>
              )}

              {manage && s.people_enabled && <TableEditorsSection project={project} edits={edits} />}

              {!!props.views?.length && (
                <AppLink project={project} views={props.views} initial={props.view} apps={apps} onApps={setApps} />
              )}

              {manage && !!props.views?.length && (
                <AppAccessSection project={project} views={props.views} initial={props.view} />
              )}

              {manage && <PublishersSection project={project} />}

              {manage && (
                <Links
                  links={s.links ?? []}
                  views={props.views ?? []}
                  apps={apps}
                  busy={busy}
                  made={made}
                  onCreate={async (name, days) => {
                    setErr(null);
                    setBusy(true);
                    try {
                      const l = await sharingApi.createLink(project, { name, expires_in_days: days });
                      setMade({ url: location.origin + l.url, path: l.url, name: l.name });
                      await load();
                      onChanged?.();
                    } catch (e) {
                      setErr((e as Error).message);
                    } finally {
                      setBusy(false);
                    }
                  }}
                  onRevoke={(id) => act(() => sharingApi.revokeLink(project, id))}
                />
              )}
            </>
          )}
        </VStack>
      </AppDialog>

      <AlertDialog
        isOpen={!!handOver}
        onOpenChange={(open) => {
          if (!open) setHandOver(null);
        }}
        title={`Make ${handOver?.user.name ?? "them"} the owner?`}
        description="They'll manage who has access and can delete the project. The current owner stays on as an editor."
        actionLabel="Make owner"
        actionVariant="primary"
        onAction={async () => {
          const m = handOver;
          setHandOver(null);
          if (m) await act(() => sharingApi.patch(project, { owner: m.user.id! }));
        }}
      />
    </>
  );
}

/** Someone to share with: a person from the user list, or an email nobody has signed in with yet. */
type Pick = SearchableItem<{ person?: Person; email?: string }>;

/** A name or email box that suggests people from the user list; with `invites`, any email will do. */
function PersonPicker(props: {
  label: string;
  /** Not suggested. */
  have: Set<string>;
  invites?: boolean;
  isDisabled?: boolean;
  value: Pick | null;
  onChange: (p: Pick | null) => void;
}) {
  const { have, invites } = props;
  const source = useMemo<SearchSource<Pick>>(
    () => ({
      bootstrap: () => [],
      async search(q) {
        const people = await sharingApi.people(q).catch(() => [] as Person[]);
        const items: Pick[] = people
          .filter((p) => p.id && !have.has(p.id))
          .map((p) => ({ id: p.id!, label: p.name, auxiliaryData: { person: p } }));
        const email = q.trim();
        if (invites && looksLikeEmail(email) && !people.some((p) => p.email === email)) {
          items.push({ id: `email:${email}`, label: email, auxiliaryData: { email } });
        }
        return items;
      },
    }),
    [have, invites],
  );
  return (
    <Typeahead<Pick>
      label={props.label}
      isLabelHidden
      placeholder="Name or email"
      searchSource={source}
      isDisabled={props.isDisabled}
      value={props.value}
      onChange={props.onChange}
      containerXstyle={styles.grow}
      emptySearchText={invites ? "Nobody matches. Type a full email to invite someone who hasn't signed in yet." : "Nobody matches. They have to sign in to the hub once first."}
      renderItem={(item) => (
        <TypeaheadItem
          item={item}
          icon={<Avatar size="xsm" name={item.label} tooltip={false} />}
          description={item.auxiliaryData?.email ? "Invite: takes effect when they first sign in" : (item.auxiliaryData?.person?.email ?? undefined)}
        />
      )}
    />
  );
}

/** A name or email box that suggests people from the user list, a role, and Share. */
export function AddPeople(props: {
  busy: boolean;
  /** The owner and everyone it is shared with: not suggested again. */
  have: Set<string>;
  onShare: (w: { user?: string; email?: string; role: Role }) => Promise<boolean>;
  /** The roles offered (default: a project's), and the button's label (default: Share). */
  roles?: { value: string; label: string; description: string }[];
  action?: string;
}) {
  const [role, setRole] = useState<Role>("viewer");
  const [picked, setPicked] = useState<Pick | null>(null);

  const target = picked?.auxiliaryData?.person ? { user: picked.auxiliaryData.person.id! } : picked?.auxiliaryData?.email ? { email: picked.auxiliaryData.email } : null;
  const share = async () => {
    if (target && (await props.onShare({ ...target, role }))) setPicked(null);
  };

  return (
    <VStack gap={2}>
      <Heading level={3}>Add people</Heading>
      <HStack gap={2} vAlign="end" wrap="wrap">
      <PersonPicker label="Add people by name or email" have={props.have} invites value={picked} onChange={setPicked} />
      <Selector label="Role" isLabelHidden options={props.roles ?? ROLES} value={role} onChange={(r) => r && setRole(r as Role)} containerXstyle={styles.role} />
      <Button variant="primary" label={props.action ?? "Share"} isDisabled={!target || props.busy} onClick={share} />
      </HStack>
    </VStack>
  );
}

function RequestRow(props: {
  person: Person;
  asked: Role;
  message: string;
  at: number;
  busy: boolean;
  onApprove: (role: Role) => void;
  onDismiss: () => void;
}) {
  const [role, setRole] = useState<Role>(props.asked);
  const name = props.person.name;
  return (
    <ListItem
      align="start"
      startContent={<Avatar size="sm" name={name} tooltip={false} />}
      label={name}
      description={
        <Text type="supporting" color="secondary">
          Asked for {props.asked === "editor" ? "edit" : "view"} access {ago(props.at)}
          {props.message ? `: “${props.message}”` : ""}
        </Text>
      }
      endContent={
        <HStack gap={1} vAlign="center">
          <Selector label={`Role to give ${name}`} isLabelHidden size="sm" variant="ghost" options={ROLES} value={role} onChange={(r) => r && setRole(r as Role)} />
          <Button size="sm" variant="primary" label="Approve" isDisabled={props.busy} onClick={() => props.onApprove(role)} />
          <Button size="sm" variant="ghost" label="Dismiss" isDisabled={props.busy} onClick={props.onDismiss} />
        </HStack>
      }
    />
  );
}

/** Options for what a link or address opens: the workbench, or one view as an app. */
const viewOptions = (views: ViewRef[]) => views.map((v) => ({ value: v.name, label: v.title || v.name, description: "As an app, full screen" }));

/**
 * The address of one view as an app: the view full screen, without the
 * workbench. It opens for whoever can already open the project; someone
 * without access gets it through a share link, below. On a hub with an apps
 * domain (EXUVIA_APPS_DOMAIN) a view can also have an address of its own,
 * `https://<name>.<domain>/`, which the project's owner names here.
 */
function AppLink(props: {
  project: string;
  views: ViewRef[];
  initial?: string;
  apps: AppAddresses | null;
  onApps: (a: AppAddresses) => void;
}) {
  const [view, setView] = useState(props.views.some((v) => v.name === props.initial) ? props.initial! : props.views[0].name);
  const [name, setName] = useState("");
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const apps = props.apps?.domain ? props.apps : null;
  const own = apps?.apps.find((a) => a.view === view);
  const url = own?.url ?? appUrl(location.origin, props.project, view);
  const title = (v: string) => props.views.find((x) => x.name === v)?.title || v;

  const change = async (fn: () => Promise<AppAddresses>) => {
    setBusy(true);
    setProblem(null);
    try {
      props.onApps(await fn());
      return true;
    } catch (e) {
      setProblem((e as Error).message);
      return false;
    } finally {
      setBusy(false);
    }
  };
  const add = async () => {
    const n = name.trim().toLowerCase();
    if (n && (await change(() => appsApi.put(props.project, n, view)))) setName("");
  };

  return (
    <VStack gap={2}>
      <VStack gap={0.5}>
        <Heading level={3}>Open a view as an app</Heading>
        <Text type="supporting" color="secondary">
          The view full screen, without the workbench, for anyone who can open the project. Parameters and the other views are under its Tools button.
        </Text>
      </VStack>
      <HStack gap={2} vAlign="end" wrap="wrap">
        <Selector label="View" isLabelHidden options={viewOptions(props.views)} value={view} onChange={(v) => v && setView(v)} containerXstyle={styles.role} />
        <TextInput label="The view's address as an app" isLabelHidden isReadOnly value={url} containerXstyle={styles.grow} />
        <CopyButton text={url} label="Copy link" size="md" variant="secondary" />
      </HStack>
      {apps && apps.apps.length > 0 && (
        <List hasDividers edge="flush">
          {apps.apps.map((a) => (
            <ListItem
              key={a.name}
              label={<Text type="code">{`${a.name}.${apps.domain}`}</Text>}
              description={`Opens ${title(a.view)}`}
              endContent={
                <HStack gap={1}>
                  <CopyButton text={a.url} label={`Copy the address of ${a.name}`} tooltip="Copy address" />
                  {apps.can_manage && (
                    <Button size="sm" variant="ghost" label="Remove" isDisabled={busy} onClick={() => change(() => appsApi.remove(props.project, a.name))} />
                  )}
                </HStack>
              }
            />
          ))}
        </List>
      )}
      {apps?.can_manage && (
        <HStack gap={2} vAlign="center" wrap="wrap">
          <TextInput
            label="Address name"
            isLabelHidden
            placeholder={`An address of its own for ${title(view)}`}
            value={name}
            onChange={(v) => {
              setName(v.toLowerCase().slice(0, 63));
              setProblem(null);
            }}
            onEnter={add}
            status={problem ? { type: "error", message: problem } : undefined}
            containerXstyle={styles.grow}
          />
          <Text type="code" color="secondary">{`.${apps.domain}`}</Text>
          <Button label="Add address" isDisabled={busy || !name.trim()} onClick={add} />
        </HStack>
      )}
    </VStack>
  );
}

function Links(props: {
  links: NonNullable<Sharing["links"]>;
  views: ViewRef[];
  apps: AppAddresses | null;
  busy: boolean;
  made: { url: string; path: string; name: string } | null;
  onCreate: (name: string, days: number | null) => void;
  onRevoke: (id: string) => void;
}) {
  const [name, setName] = useState("");
  const [expiry, setExpiry] = useState("0");
  // What the new link opens: the workbench (""), or a view as an app.
  const [opens, setOpens] = useState("");
  // A view with an address of its own opens the link there.
  const own = opens ? props.apps?.apps.find((a) => a.view === opens) : undefined;
  const made = !props.made ? "" : own ? linkOnAppHost(own.url, props.made.path) : linkToApp(props.made.url, opens || null);
  const create = () => {
    props.onCreate(name.trim(), EXPIRY[Number(expiry)].days);
    setName("");
  };
  return (
    <VStack gap={2}>
      <VStack gap={0.5}>
        <Heading level={3}>Share links</Heading>
        <Text type="supporting" color="secondary">
          Anyone with a link can open this project read-only, without signing in. Revoke a link to close it.
        </Text>
      </VStack>
      {props.made && (
        <Banner status="success" title="Link created. It is shown once: copy it now." collapsible={false}>
          <HStack gap={2} vAlign="end" wrap="wrap">
            {props.views.length > 0 && (
              <Selector
                label="What the link opens"
                isLabelHidden
                options={[{ value: "", label: "The workbench", description: "The graph, the code and every view" }, ...viewOptions(props.views)]}
                value={opens}
                onChange={(v) => setOpens(v ?? "")}
                containerXstyle={styles.role}
              />
            )}
            <TextInput label="The new link" isLabelHidden isReadOnly value={made} containerXstyle={styles.grow} />
            <CopyButton text={made} label="Copy link" size="md" variant="secondary" />
          </HStack>
        </Banner>
      )}
      {props.links.length > 0 && (
        <List hasDividers edge="flush">
          {props.links.map((l) => (
            <ListItem
              key={l.id}
              label={
                <HStack gap={2} vAlign="center" xstyle={l.expired ? styles.expired : undefined}>
                  <Text maxLines={1}>{l.name}</Text>
                  <Text type="code" color="secondary">
                    …{l.hint}
                  </Text>
                  {l.expired && <Badge variant="warning" label="Expired" />}
                </HStack>
              }
              description={`${l.expired ? "Expired" : l.expires_at ? `Expires ${new Date(l.expires_at * 1000).toLocaleDateString()}` : "No expiry"} · ${l.last_used ? `opened ${ago(l.last_used)}` : "never opened"}`}
              endContent={<Button size="sm" variant="ghost" label="Revoke" isDisabled={props.busy} onClick={() => props.onRevoke(l.id)} />}
            />
          ))}
        </List>
      )}
      <HStack gap={2} vAlign="end" wrap="wrap">
        <TextInput
          label="Link name"
          isLabelHidden
          placeholder="What it's for (e.g. the board)"
          value={name}
          onChange={(v) => setName(v.slice(0, 80))}
          onEnter={create}
          containerXstyle={styles.grow}
        />
        <Selector
          label="Link expiry"
          isLabelHidden
          options={EXPIRY.map((x, i) => ({ value: String(i), label: x.label }))}
          value={expiry}
          onChange={(v) => v && setExpiry(v)}
          containerXstyle={styles.role}
        />
        <Button label="Create link" isDisabled={props.busy} onClick={create} />
      </HStack>
    </VStack>
  );
}

function AppAccessSection(props: { project: string; views: ViewRef[]; initial?: string }) {
  const [view, setView] = useState(props.initial ?? props.views[0]?.name ?? "");
  const [info, setInfo] = useState<AppAccessSummary | null>(null);
  const [selectedReads, setSelectedReads] = useState<string[]>([]);
  const [email, setEmail] = useState("");
  const [grantRole, setGrantRole] = useState("");
  const [policyText, setPolicyText] = useState("");
  const [policyDirty, setPolicyDirty] = useState(false);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  const syncInfo = useCallback((res: AppAccessSummary) => {
    setInfo(res);
    setSelectedReads(res.approved_reads);
    setPolicyText(res.policy ? JSON.stringify(res.policy, null, 2) : "");
    setPolicyDirty(false);
    setGrantRole((cur) => (cur && res.policy_roles.includes(cur) ? cur : ""));
  }, []);

  const load = useCallback(() => {
    if (!view) return;
    sharingApi.appAccess(props.project, view).then(
      (res) => {
        syncInfo(res);
        setErr(null);
      },
      (e: Error) => setErr(e.message),
    );
  }, [props.project, view, syncInfo]);

  useEffect(() => {
    load();
  }, [load]);

  const edits = props.views.find((v) => v.name === view)?.edits;

  const toggleRead = (node: string, on: boolean) => {
    setSelectedReads((cur) => (on ? [...new Set([...cur, node])] : cur.filter((x) => x !== node)));
  };

  const saveApprovals = async () => {
    setBusy(true);
    setErr(null);
    try {
      const res = await sharingApi.approveAppOutputs(props.project, view, { reads: selectedReads, docs: info?.approved_docs ?? [] });
      syncInfo(res);
    } catch (e) {
      setErr((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const savePolicy = async () => {
    const trimmed = policyText.trim();
    if (!trimmed) return;
    let parsed: unknown;
    try {
      parsed = JSON.parse(trimmed);
    } catch (e) {
      setErr(`Invalid policy JSON: ${(e as Error).message}`);
      return;
    }
    if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
      setErr("Policy must be a JSON object.");
      return;
    }
    setBusy(true);
    setErr(null);
    try {
      const res = await sharingApi.setAppPolicy(props.project, view, parsed as Record<string, unknown>);
      syncInfo(res);
    } catch (e) {
      setErr((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const removePolicy = async () => {
    setBusy(true);
    setErr(null);
    try {
      const res = await sharingApi.deleteAppPolicy(props.project, view);
      syncInfo(res);
    } catch (e) {
      setErr((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const grantUser = async () => {
    if (!email.trim()) return;
    setBusy(true);
    setErr(null);
    try {
      const res = await sharingApi.grantAppAccess(props.project, view, {
        kind: "user",
        email: email.trim(),
        role: grantRole || null,
        reads: selectedReads,
        docs: info?.approved_docs ?? [],
      });
      syncInfo(res);
      setEmail("");
    } catch (e) {
      setErr((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const updateRole = async (grantId: string, nextRole: string) => {
    setBusy(true);
    setErr(null);
    try {
      const res = await sharingApi.updateAppGrantRole(props.project, view, grantId, nextRole || null);
      syncInfo(res);
    } catch (e) {
      setErr((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const revoke = async (grantId: string) => {
    setBusy(true);
    setErr(null);
    try {
      const res = await sharingApi.revokeAppAccess(props.project, view, grantId);
      syncInfo(res);
    } catch (e) {
      setErr((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const roleOptions = useMemo(
    () => [
      { value: "", label: "Policy default / table" },
      ...(info?.policy_roles ?? []).map((r) => ({ value: r, label: r })),
    ],
    [info?.policy_roles],
  );

  return (
    <Collapsible
      trigger={
        <HStack gap={2} vAlign="center">
          <Heading level={3}>App-only reader access</Heading>
          {info && info.grants.length > 0 && <Badge variant="info" label={info.grants.length} />}
          {info && info.policy_version > 0 && <Badge variant="success" label={`Policy v${info.policy_version}`} />}
          {info && info.unapproved_reads.length > 0 && <Badge variant="warning" label="New inputs" />}
        </HStack>
      }
    >
      <VStack gap={3}>
        <Text type="supporting" color="secondary">
          Grant readers access to one published app and its approved current outputs without exposing the workbench, code, other nodes, or run history.
        </Text>
        {props.views.length > 1 && (
          <Selector
            size="sm"
            label="Published app"
            options={props.views.map((v) => ({ value: v.name, label: v.title || v.name }))}
            value={view}
            onChange={(v) => v && setView(v)}
          />
        )}
        {!!edits?.length && (
          <Text type="supporting" color="secondary">
            {`People can fill in ${edits.join(", ")} in this app. A reader sees the app either way, but can do that only when you also give them ${edits.length === 1 ? "the table" : "the tables"}, under Tables to fill in.`}
          </Text>
        )}
        {err && <Banner status="error" title={err} />}
        {info?.broader_access?.has_broader_access && (
          <Banner
            status="warning"
            title="Separate project access grants broader permissions than this app"
            description={info.broader_access.warnings.join(" ")}
          />
        )}
        {info && info.unapproved_reads.length > 0 && (
          <Banner
            status="warning"
            title={`Unapproved inputs: ${info.unapproved_reads.join(", ")}`}
            description="App-only readers cannot read newly added inputs until you approve them below."
          />
        )}
        {info && info.browser_payload.length > 0 && (
          <VStack gap={1.5}>
            <Text type="supporting" weight="medium">
              Approved current outputs (delivered to the browser)
            </Text>
            {info.browser_payload.map((p) => (
              <CheckboxInput
                key={p.node}
                size="sm"
                label={`${p.node}${p.rows != null ? ` (${p.rows} rows)` : ""}${p.columns.length ? ` — ${p.columns.slice(0, 5).join(", ")}` : ""}${p.private_policy_node ? " (private policy table)" : ""}`}
                value={selectedReads.includes(p.node)}
                isDisabled={busy || Boolean(p.private_policy_node)}
                onChange={(on) => toggleRead(p.node, on)}
              />
            ))}
            <HStack>
              <Button size="sm" label="Save approved outputs" isDisabled={busy} onClick={() => void saveApprovals()} />
            </HStack>
          </VStack>
        )}
        <VStack gap={1.5}>
          <Text type="supporting" weight="medium">
            Server-enforced data policy (JSON)
          </Text>
          <Text type="supporting" color="secondary">
            Restrict rows, visible columns, safe-grain aggregates, and output access per authenticated reader. Private entitlement and role nodes stay hidden from readers.
          </Text>
          {info && info.policy_private_nodes.length > 0 && (
            <Text type="supporting" color="secondary">
              Private policy nodes: {info.policy_private_nodes.join(", ")}
            </Text>
          )}
          <TextArea
            label="Data policy JSON"
            isLabelHidden
            rows={6}
            value={policyText}
            isDisabled={busy}
            placeholder='{"identity": "uid", "roles": {"employee": {"outputs": {"spend": {"mode": "row_filter", "column": "employee_id", "entitlement": {"node": "entitlements", "reader_column": "reader_uid", "target_column": "employee_id"}}}}}}'
            onChange={(v) => {
              setPolicyText(v);
              setPolicyDirty(true);
            }}
          />
          <HStack gap={2}>
            <Button size="sm" label="Save policy" isDisabled={busy || !policyText.trim() || (!policyDirty && Boolean(info?.policy))} onClick={() => void savePolicy()} />
            {info?.policy && (
              <Button size="sm" variant="ghost" label="Remove policy" isDisabled={busy} onClick={() => void removePolicy()} />
            )}
          </HStack>
        </VStack>
        {info && info.grants.length > 0 && (
          <List density="compact" hasDividers edge="flush">
            {info.grants.map((g) => (
              <ListItem
                key={g.id}
                label={g.label}
                description={`${g.principal_kind === "group" ? "Group" : g.email || "User"} · ${g.role ? `role: ${g.role}` : "app-only reader"}`}
                endContent={
                  <HStack gap={1} vAlign="center">
                    {info.policy_roles.length > 0 && (
                      <Selector
                        size="sm"
                        variant="ghost"
                        label={`App role for ${g.label}`}
                        isLabelHidden
                        options={roleOptions}
                        value={g.role ?? ""}
                        isDisabled={busy}
                        onChange={(r) => void updateRole(g.id, r ?? "")}
                      />
                    )}
                    <Button size="sm" variant="ghost" label="Revoke" isDisabled={busy} onClick={() => void revoke(g.id)} />
                  </HStack>
                }
              />
            ))}
          </List>
        )}
        <HStack gap={2} vAlign="end" wrap="wrap">
          <TextInput
            size="sm"
            label="Reader email"
            placeholder="reader@example.com"
            value={email}
            isDisabled={busy}
            onChange={setEmail}
            onEnter={() => void grantUser()}
            containerXstyle={styles.grow}
          />
          {info && info.policy_roles.length > 0 && (
            <Selector
              size="sm"
              label="App role"
              options={roleOptions}
              value={grantRole}
              isDisabled={busy}
              onChange={(r) => setGrantRole(r ?? "")}
              containerXstyle={styles.role}
            />
          )}
          <Button size="sm" label="Grant app access" isDisabled={busy || !email.trim()} onClick={() => void grantUser()} />
        </HStack>
      </VStack>
    </Collapsible>
  );
}

/** Who may fill in an editable table and open nothing else of the project (exuvia/table_grants.py). */
function TableEditorsSection({ project, edits }: { project: string; edits: Set<string> }) {
  const [info, setInfo] = useState<TableEditors | null>(null);
  const [picked, setPicked] = useState<Pick | null>(null);
  const [chosen, setChosen] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  useEffect(() => {
    // Opened by an owner, so a failure is worth saying.
    sharingApi.tableEditors(project).then(
      (r) => {
        setInfo(r);
        const open = r.tables.filter((t) => !t.refused);
        if (open.length === 1) setChosen([open[0].name]);
      },
      (e: Error) => setErr(e.message),
    );
  }, [project]);

  const act = async (change: () => Promise<TableEditors>) => {
    setBusy(true);
    setErr(null);
    try {
      setInfo(await change());
      return true;
    } catch (e) {
      setErr((e as Error).message);
      // Refused, perhaps because somebody else changed them since: show how they are.
      sharingApi.tableEditors(project).then(setInfo, () => {});
      return false;
    } finally {
      setBusy(false);
    }
  };

  if (!info) return err ? <Banner status="error" title={err} /> : null;
  if (!info.tables.length && !info.editors.length) return null;
  const person = picked?.auxiliaryData?.person;
  const link = (tables: string[]) => location.origin + tableUrl(project, tables[0]);

  return (
    <VStack gap={2}>
      <Heading level={3}>Tables to fill in</Heading>
      <Text type="supporting" color="secondary">
        Someone who isn't an editor can fill in a table you give them: they see its rows, its history and who made each change, and nothing else of the project. What they enter runs what reads the table.
      </Text>
      {err && <Banner status="error" title={err} />}
      {info.editors.length > 0 && (
        <List density="compact" hasDividers edge="flush">
          {info.editors.map((g) => {
            const names = g.tables.map((t) => t.name);
            const waiting = g.tables.filter((t) => t.problem === "source").map((t) => t.name);
            const about = (t: string) => info.tables.find((x) => x.name === t)?.source;
            return (
              <ListItem
                key={g.id}
                startContent={<Avatar size="sm" name={g.user.name} tooltip={false} />}
                label={g.user.name}
                description={
                  <VStack gap={0.5}>
                    <Text type="supporting" color="secondary">
                      {[g.tables.map((t) => (t.problem === "gone" ? `${t.name} (no longer a table)` : t.name)).join(", "), g.last_used ? `last filled in ${ago(g.last_used)}` : null].filter(Boolean).join(" · ")}
                    </Text>
                    {waiting.length > 0 && (
                      <Text type="supporting">{`The code now shows other rows beside ${waiting.map((t) => `${t} (from ${about(t)})`).join(", ")}: ${g.user.name} doesn't see them until you allow it.`}</Text>
                    )}
                  </VStack>
                }
                endContent={
                  <HStack gap={1} vAlign="center">
                    {waiting.length > 0 && <Button size="sm" label="Allow" isDisabled={busy} onClick={() => void act(() => sharingApi.giveTables(project, { user: g.user.id }, waiting))} />}
                    <CopyButton text={link(names)} label="Copy link" tooltip={`Copy ${g.user.name}'s link to ${names[0]}`} />
                    <MoreMenu
                      size="sm"
                      label={`More for ${g.user.name}`}
                      isDisabled={busy}
                      alignment="end"
                      items={[
                        ...(names.length > 1 ? names.map((t) => ({ label: `Take back ${t}`, onClick: () => void act(() => sharingApi.setTables(project, g.id, names.filter((x) => x !== t))) })) : []),
                        { label: names.length > 1 ? "Take back all" : `Take back ${names[0]}`, variant: "destructive" as const, onClick: () => void act(() => sharingApi.takeTables(project, g.id)) },
                      ]}
                    />
                  </HStack>
                }
              />
            );
          })}
        </List>
      )}
      {info.tables.map((t) => (
        <CheckboxInput
          key={t.name}
          size="sm"
          label={t.name}
          description={t.refused ?? (t.source ? `Shows ${t.shows.length ? `${t.shows.join(", ")} ` : "rows "}from ${t.source}` : undefined)}
          value={chosen.includes(t.name)}
          isDisabled={busy || !!t.refused}
          onChange={(on) => setChosen((cur) => (on ? [...cur, t.name] : cur.filter((x) => x !== t.name)))}
        />
      ))}
      <HStack gap={2} vAlign="end" wrap="wrap">
        <PersonPicker label="Who fills them in" have={edits} isDisabled={busy} value={picked} onChange={setPicked} />
        <Button
          label="Give"
          isDisabled={busy || !person?.id || !chosen.length}
          onClick={async () => {
            if (await act(() => sharingApi.giveTables(project, { user: person!.id! }, chosen))) setPicked(null);
          }}
        />
      </HStack>
    </VStack>
  );
}

function PublishersSection(props: { project: string }) {
  const [info, setInfo] = useState<PublishersSummary | null>(null);
  const [name, setName] = useState("");
  const [selectedNodes, setSelectedNodes] = useState<string[]>([]);
  const [createdToken, setCreatedToken] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  const load = useCallback(() => {
    sharingApi.publishers(props.project).then(
      (res) => {
        setInfo(res);
        setSelectedNodes((cur) => (cur.length ? cur.filter((n) => res.push_nodes.includes(n)) : res.push_nodes.slice(0, 1)));
      },
      () => {},
    );
  }, [props.project]);

  useEffect(() => {
    load();
  }, [load]);

  if (!info || info.push_nodes.length === 0) return null;

  const toggleNode = (node: string, on: boolean) => {
    setSelectedNodes((cur) => (on ? [...new Set([...cur, node])] : cur.filter((x) => x !== node)));
  };

  const createToken = async () => {
    if (!selectedNodes.length) return;
    setBusy(true);
    setErr(null);
    setCreatedToken(null);
    try {
      const res = await sharingApi.createPublisher(props.project, {
        kind: "token",
        name: name.trim() || "Data publisher",
        nodes: selectedNodes,
      });
      if (res.token) setCreatedToken(res.token);
      setName("");
      load();
    } catch (e) {
      setErr((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const revoke = async (id: string) => {
    setBusy(true);
    setErr(null);
    try {
      await sharingApi.revokePublisher(props.project, id);
      load();
    } catch (e) {
      setErr((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <Collapsible
      trigger={
        <HStack gap={2} vAlign="center">
          <Heading level={3}>Data publishers</Heading>
          {info.publishers.length > 0 && <Badge variant="info" label={info.publishers.length} />}
        </HStack>
      }
    >
      <VStack gap={3}>
        <Text type="supporting" color="secondary">
          Grant revocable publish-only credentials for named push nodes without granting editor access to project code, secrets, or other nodes.
        </Text>
        {err && <Banner status="error" title={err} />}
        {createdToken && (
          <Banner status="success" title="Publisher token created. It is shown once: copy it now." collapsible={false}>
            <Code text={createdToken} label="Copy token" />
          </Banner>
        )}
        {info.publishers.length > 0 && (
          <List density="compact" hasDividers edge="flush">
            {info.publishers.map((p) => (
              <ListItem
                key={p.id}
                label={p.name || p.user_name || p.token_hint || p.id}
                description={`${p.kind === "token" ? `Token …${p.token_hint ?? ""}` : p.user_email ?? "User"} · nodes: ${p.nodes.join(", ")}`}
                endContent={<Button size="sm" variant="ghost" label="Revoke" isDisabled={busy} onClick={() => void revoke(p.id)} />}
              />
            ))}
          </List>
        )}
        <VStack gap={1.5}>
          <Text type="supporting" weight="medium">
            Approved push nodes
          </Text>
          {info.push_nodes.map((n) => (
            <CheckboxInput
              key={n}
              size="sm"
              label={n}
              value={selectedNodes.includes(n)}
              isDisabled={busy}
              onChange={(on) => toggleNode(n, on)}
            />
          ))}
        </VStack>
        <HStack gap={2} vAlign="end" wrap="wrap">
          <TextInput
            size="sm"
            label="Publisher label"
            placeholder="Daily ETL feed"
            value={name}
            isDisabled={busy}
            onChange={setName}
            onEnter={() => void createToken()}
            containerXstyle={styles.grow}
          />
          <Button size="sm" label="Create publisher token" isDisabled={busy || !selectedNodes.length} onClick={() => void createToken()} />
        </HStack>
      </VStack>
    </Collapsible>
  );
}
