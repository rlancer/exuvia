import { useState, type Ref } from "react";
import { FileInput } from "@astryxdesign/core/FileInput";
import { TextArea } from "@astryxdesign/core/TextArea";

/** The longest value the server keeps (exuvia/envvars.py MAX_VALUE_CHARS). */
const MAX_VALUE = 32_768;

/** A variable's or a secret's value: typed or pasted with its lines kept, or read from a key file. */
export function ValueInput({ ref, label = "Value", description, value, onChange }: {
  ref?: Ref<HTMLTextAreaElement>;
  label?: string;
  description: string;
  value: string;
  onChange: (value: string) => void;
}) {
  // The file the value came from, shown for as long as the value is still its text.
  const [loaded, setLoaded] = useState<{ file: File; text: string } | null>(null);
  const [problem, setProblem] = useState<string | null>(null);

  const load = async (picked: File | File[] | null) => {
    const file = Array.isArray(picked) ? (picked[0] ?? null) : picked;
    setProblem(null);
    setLoaded(null);
    if (!file) return;
    const text = await file.text();
    if (text.includes("\u0000") || text.includes("\uFFFD")) {
      setProblem(`${file.name} is not a text file. A binary key goes in as base64 text.`);
      return;
    }
    setLoaded({ file, text });
    onChange(text);
  };

  return (
    <>
      <TextArea
        ref={ref}
        label={label}
        description={description}
        value={value}
        rows={3}
        hasSpellCheck={false}
        htmlMaxLength={MAX_VALUE}
        onChange={(v) => {
          setProblem(null);
          onChange(v);
        }}
      />
      <FileInput
        label="Or load it from a file"
        description="A key or certificate file (.pem, .key, .json): its text becomes the value."
        placeholder="Choose a file"
        value={loaded?.text === value ? loaded.file : null}
        maxSize={MAX_VALUE}
        status={problem ? { type: "error", message: problem } : undefined}
        onChange={(f) => void load(f)}
      />
    </>
  );
}
