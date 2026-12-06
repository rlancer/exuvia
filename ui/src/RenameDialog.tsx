import { useState } from "react";
import { Banner } from "@astryxdesign/core/Banner";
import { Button } from "@astryxdesign/core/Button";
import { TextInput } from "@astryxdesign/core/TextInput";
import { VStack } from "@astryxdesign/core/VStack";
import { AppDialog } from "./ui/AppDialog";

/** The longest name the server takes (exuvia/project.py NAME_MAX). */
export const NAME_MAX = 100;

/** Why `name` can't be a project's name, or null when it can (exuvia/project.py clean_name). Empty is fine: the project shows its id. */
export function nameProblem(name: string): string | null {
  const n = name.trim();
  // eslint-disable-next-line no-control-regex
  if (/[\u0000-\u001f\u007f-\u009f\u2028\u2029\u202a-\u202e\u2066-\u2069]/.test(n)) return "A name is one line, without tabs.";
  const length = [...n].length; // characters, as the server counts them (an emoji is one)
  if (length > NAME_MAX) return `At most ${NAME_MAX} characters (this is ${length}).`;
  return null;
}

/**
 * Rename a project: its display name only. The id stays, so its address,
 * links, sharing and outputs don't change; the dialog says so. `save` sends
 * the new name and throws what went wrong.
 */
export function RenameDialog(props: { id: string; name: string; save: (name: string) => Promise<void>; onClose: () => void }) {
  const { id } = props;
  const [name, setName] = useState(props.name === id ? "" : props.name);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const problem = nameProblem(name);
  const unchanged = (name.trim() || id) === props.name;

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (problem || busy) return;
    if (unchanged) return props.onClose();
    setErr(null);
    setBusy(true);
    try {
      await props.save(name.trim());
      props.onClose();
    } catch (e) {
      setBusy(false);
      setErr((e as Error).message);
    }
  };

  return (
    <AppDialog
      title="Rename project"
      subtitle={`Its id, ${id}, stays: links to it keep working.`}
      purpose="form"
      onClose={props.onClose}
      onSubmit={submit}
      footer={(formId) => (
        <>
          <Button variant="ghost" label="Cancel" onClick={props.onClose} />
          <Button type="submit" form={formId} variant="primary" label="Rename" isDisabled={!!problem || busy} />
        </>
      )}
    >
      <VStack gap={4}>
        <TextInput
          label="Name"
          hasAutoFocus
          placeholder={id}
          description="Left empty, the project shows its id."
          autoComplete="off"
          value={name}
          onChange={setName}
          status={problem ? { type: "error", message: problem } : undefined}
        />
        {err && <Banner role="alert" status="error" title={err} />}
      </VStack>
    </AppDialog>
  );
}
