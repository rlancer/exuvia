import { useEffect, useState } from "react";
import * as stylex from "@stylexjs/stylex";
import { spacingVars } from "@astryxdesign/core/theme/tokens.stylex";
import { Banner } from "@astryxdesign/core/Banner";
import { Button } from "@astryxdesign/core/Button";
import { HStack } from "@astryxdesign/core/HStack";
import { Text } from "@astryxdesign/core/Text";
import { sinceText } from "./shownWords";

/** What every kind of block in the chat says of the outputs it was shown from (`api.shownRows`, `api.shownView`). */
interface Since {
  changed: string[];
  gone: string[];
  edited?: boolean;
}

interface Read<T> {
  current: boolean;
  data: T | null;
  error: string | null;
}

/**
 * What the agent showed, read for its block: as it was then, or as it is now
 * once `current` is asked for. While the other is on its way, the one before
 * stays on screen. `load` is one of `api`'s functions: the same one each time.
 */
export function useShown<T extends Since>(load: (chat: string, id: string, current: boolean) => Promise<T>, chat: string, id: string, enabled = true) {
  const [current, setCurrent] = useState(false);
  const [read, setRead] = useState<Read<T> | null>(null);
  useEffect(() => {
    if (!enabled) return;
    let live = true;
    load(chat, id, current).then(
      (data) => live && setRead({ current, data, error: null }),
      (e: Error) => live && setRead({ current, data: null, error: e.message }),
    );
    return () => {
      live = false;
    };
  }, [load, chat, id, current, enabled]);
  return { read, current, setCurrent, loading: read?.current !== current };
}

/** Under a block: which figures these are, where there are newer ones, and the way from one to the other. `lead` is said first. */
export function ShownSince({
  read,
  at,
  current,
  loading,
  onCurrent,
  lead,
}: {
  read: Read<Since> | null;
  at: number;
  current: boolean;
  loading: boolean;
  onCurrent: (current: boolean) => void;
  lead?: string | null;
}) {
  if (!read) return null;
  const since = read.data && sinceText(read.data, at, read.current);
  // Nothing to go back to where the output then is gone.
  const offers = (read.error || since) && !(read.current && read.data?.gone.length);
  return (
    <>
      {read.error && <Banner status="error" title={read.error} />}
      {(since || lead || read.error) && (
        <HStack gap={2} hAlign="between" vAlign="center">
          <Text type="supporting" color="secondary" hasTabularNumbers>
            {[lead, since].filter(Boolean).join(" · ")}
          </Text>
          {offers && (
            <Button
              size="sm"
              variant="ghost"
              label={current ? "Show as answered" : "Show current"}
              isLoading={loading}
              onClick={() => onCurrent(!current)}
              xstyle={shownStyles.keep}
            />
          )}
        </HStack>
      )}
    </>
  );
}

export const shownStyles = stylex.create({
  block: { display: "flex", flexDirection: "column", gap: spacingVars["--spacing-2"], minWidth: 0, margin: 0 },
  // Beside a line that wraps, the button keeps its whole label.
  keep: { flexShrink: 0 },
});
