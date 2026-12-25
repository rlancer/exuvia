import { useMemo, useState } from "react";
import { Banner } from "@astryxdesign/core/Banner";
import { Button } from "@astryxdesign/core/Button";
import { HStack } from "@astryxdesign/core/HStack";
import { Text } from "@astryxdesign/core/Text";
import { TextArea } from "@astryxdesign/core/TextArea";
import { TextInput } from "@astryxdesign/core/TextInput";
import { Token } from "@astryxdesign/core/Token";
import { Tokenizer } from "@astryxdesign/core/Tokenizer";
import { createStaticSource } from "@astryxdesign/core/Typeahead";
import { VStack } from "@astryxdesign/core/VStack";
import type { Project } from "./api";
import { descriptionProblem, tagsProblem, withTags } from "./projectInfo";
import { nameProblem } from "./RenameDialog";

export type GeneralChange = { name?: string; description?: string; tags?: string[] };

const items = (tags: string[]) => tags.map((t) => ({ id: t, label: t }));

/**
 * What the project is called and what it is about: its name, description and
 * tags, which the hub's home page lists and searches. Edited in place and
 * saved together; a viewer reads them.
 */
export function GeneralSettings(props: {
  project: Pick<Project, "id" | "name" | "description" | "tags">;
  canEdit: boolean;
  /** Tags other projects on the hub have, offered while typing one. */
  known: string[];
  /** Send what changed; throws what went wrong. */
  save: (change: GeneralChange) => Promise<void>;
}) {
  const { project, known } = props;
  const saved = { name: project.name === project.id ? "" : project.name, description: project.description ?? "", tags: project.tags ?? [] };
  // Only what was touched here: the rest follows the project, which a teammate or the agent may change meanwhile.
  const [draft, setDraft] = useState<GeneralChange>({});
  const [typed, setTyped] = useState(""); // a tag not entered yet: Save takes it too
  const [saves, setSaves] = useState(0); // a new Tokenizer after each save: it keeps its typed text to itself
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const source = useMemo(() => createStaticSource(items(known)), [known]);

  if (!props.canEdit) {
    return (
      <VStack gap={2}>
        <Text weight="semibold">{project.name}</Text>
        <Text color={saved.description ? undefined : "secondary"}>{saved.description || "No description."}</Text>
        {saved.tags.length > 0 && (
          <HStack gap={1} wrap="wrap">
            {saved.tags.map((t) => (
              <Token key={t} size="sm" label={t} />
            ))}
          </HStack>
        )}
      </VStack>
    );
  }

  const name = draft.name ?? saved.name;
  const description = draft.description ?? saved.description;
  const tags = draft.tags ?? saved.tags;
  const allTags = withTags(tags, typed);
  const problems = { name: nameProblem(name), description: descriptionProblem(description), tags: tagsProblem(allTags) };
  const change: GeneralChange = {};
  if (name.trim() !== saved.name) change.name = name.trim();
  if (description.trim() !== saved.description) change.description = description.trim();
  if (allTags.join() !== saved.tags.join()) change.tags = allTags;
  const changed = Object.keys(change).length > 0;
  const error = (message: string | null) => (message ? ({ type: "error", message } as const) : undefined);

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (busy || !changed || problems.name || problems.description || problems.tags) return;
    setBusy(true);
    setErr(null);
    try {
      await props.save(change);
      setDraft({});
      setTyped("");
      setSaves((n) => n + 1);
    } catch (e) {
      setErr((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <form onSubmit={submit}>
      <VStack gap={4}>
        <TextInput
          label="Name"
          placeholder={project.id}
          description={`Its id, ${project.id}, stays: links to it keep working.`}
          autoComplete="off"
          value={name}
          onChange={(name) => setDraft((d) => ({ ...d, name }))}
          status={error(problems.name)}
        />
        <TextArea
          label="Description"
          isOptional
          description="Without one, the hub's home page shows how the README starts."
          rows={3}
          placeholder="What the project is for, in a sentence or two"
          value={description}
          onChange={(description) => setDraft((d) => ({ ...d, description }))}
          status={error(problems.description)}
        />
        <Tokenizer
          key={saves}
          label="Tags"
          isOptional
          description="Press Enter after each one. People find projects by them."
          placeholder={tags.length ? undefined : "risk, daily, …"}
          searchSource={source}
          hasCreate
          hasEntriesOnFocus={known.length > 0}
          debounceMs={0}
          value={items(tags)}
          onChange={(next) => {
            setDraft((d) => ({ ...d, tags: withTags([], next.map((t) => t.label).join(",")) }));
            setTyped("");
          }}
          onChangeQuery={setTyped}
          status={error(problems.tags)}
        />
        {err && <Banner role="alert" status="error" title="Couldn't save" description={err} />}
        <HStack gap={2}>
          <Button type="submit" size="sm" label="Save" isLoading={busy} isDisabled={!changed || busy || !!(problems.name || problems.description || problems.tags)} />
        </HStack>
      </VStack>
    </form>
  );
}
