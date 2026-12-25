import { Avatar } from "@astryxdesign/core/Avatar";
import { AvatarGroup, AvatarGroupOverflow } from "@astryxdesign/core/AvatarGroup";
import { Tooltip } from "@astryxdesign/core/Tooltip";
import { doing, people, type PresenceSession } from "./presence";
import { useMe } from "./useMe";

/** How many faces the app bar shows before "+n", where it has room (`most` where it has not). */
const SHOWN = 4;

/**
 * Who else has the project open (presence.ts): a face for each person, in
 * the app bar beside Share. Their tooltip says what they are on and whether
 * they are editing it. Nothing when nobody else is here.
 */
export function PresenceFaces(props: { others: PresenceSession[]; most?: number }) {
  const me = useMe()?.user?.id ?? null;
  const ps = people(props.others, me);
  if (!ps.length) return null;
  const most = props.most ?? SHOWN;
  const hidden = ps.slice(most);
  return (
    <AvatarGroup size="sm" data-testid="presence">
      {ps.slice(0, most).map((p) => (
        <Avatar key={p.key} name={p.name ?? undefined} alt={p.label} tooltip={doing(p)} />
      ))}
      {hidden.length > 0 && (
        <Tooltip content={hidden.map(doing).join("\n")}>
          <AvatarGroupOverflow count={hidden.length} />
        </Tooltip>
      )}
    </AvatarGroup>
  );
}
