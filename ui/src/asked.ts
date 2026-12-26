import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "./api";
import { requestsOf, type AskedState, type Item } from "./chat";
import { onPageEvent } from "./pageEvents";

const NONE: Record<string, AskedState> = {};

/**
 * Where the requests in a chat stand, by their ids: read as they appear, and
 * again when the project's variables or packages change, since one can be
 * answered on the Settings page or by someone else. A chat with none asks
 * nothing of the server.
 */
export function useAsked(chat: string | null, items: Item[]) {
  const [read, setRead] = useState<{ chat: string | null; states: Record<string, AskedState>; error: string | null }>({ chat: null, states: NONE, error: null });
  const ids = requestsOf(items).map((a) => a.id).join(" ");
  // The latest read wins: an answer to an earlier one may arrive after it.
  const turn = useRef(0);
  const refresh = useCallback(async () => {
    const mine = ++turn.current;
    if (!chat || !ids) return;
    try {
      const states = await api.asked(chat);
      if (mine === turn.current) setRead({ chat, states, error: null });
    } catch (e) {
      if (mine === turn.current) setRead((r) => ({ chat, states: r.chat === chat ? r.states : NONE, error: (e as Error).message }));
    }
  }, [chat, ids]);
  useEffect(() => {
    void refresh();
    // `hello`: the page's stream was closed for a while, and what came then was missed.
    return onPageEvent((e) => {
      if (e.type === "env" || e.type === "packages" || e.type === "hello") void refresh();
    });
  }, [refresh]);
  return { states: read.chat === chat ? read.states : NONE, error: read.error, refresh };
}
