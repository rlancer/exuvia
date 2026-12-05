import { Button } from "@astryxdesign/core/Button";
import { hostActionUrl } from "./host";
import { IconChevronLeft, IconPost } from "./icons";
import type { Params } from "./views/protocol";
import { useMe } from "./useMe";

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
 * bar beside Share: each a link to a page of the host's about this project
 * and the run parameters in view.
 */
export function HostActions(props: { project: string; params: Params; isIconOnly?: boolean }) {
  const actions = useMe()?.host?.actions ?? [];
  return (
    <>
      {actions.map((a) => (
        <Button
          key={a.label}
          label={a.label}
          icon={<IconPost />}
          isIconOnly={props.isIconOnly}
          tooltip={a.description ?? a.label}
          href={hostActionUrl(a.url, props.project, props.params)}
        />
      ))}
    </>
  );
}

/** Whether the server picks new projects' ids (EXUVIA_PROJECT_IDS=generated): the dialogs then ask for a name only. */
export function useGeneratedIds(): boolean {
  return useMe()?.host?.project_ids === "generated";
}
