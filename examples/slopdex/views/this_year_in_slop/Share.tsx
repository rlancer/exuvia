import { useState } from "react";

/** The phone's own sheet where there is one, else the address on the clipboard. */
export function Share({ label, text, url, dark }: { label: string; text: string; url: string; dark?: boolean }) {
  const [said, setSaid] = useState("");
  const share = async () => {
    try {
      if (navigator.share) return await navigator.share({ title: "The Sloppies", text, url });
      await navigator.clipboard.writeText(url);
      setSaid("Link copied");
    } catch (e) {
      if ((e as Error).name !== "AbortError") setSaid("Copy the address above");
    }
  };
  return (
    <button className={dark ? "button dark" : "button"} onClick={share} aria-live="polite">
      {said || label}
    </button>
  );
}
