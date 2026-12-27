import { useEffect, useState, type ReactNode } from "react";
import { DropdownMenu, type DropdownMenuOption } from "@astryxdesign/core/DropdownMenu";
import { IconButton } from "@astryxdesign/core/IconButton";
import { Kbd } from "@astryxdesign/core/Kbd";
import { COPY_WORDS, useCopy } from "./ui/useCopy";
import { IconCheck, IconChevronDown, IconClose, IconCopy, IconDownload, IconFolder, IconGear, IconPencil, IconShare, IconTag, IconTrash, IconLink } from "./icons";
import { pickedBy, projectMenu, type ProjectAction, type ProjectMenuAllows } from "./projectMenuItems";

const ICONS: Record<ProjectAction, ReactNode> = {
  rename: <IconPencil />,
  copy: <IconCopy />,
  share: <IconShare />,
  link: <IconLink />,
  group: <IconFolder />,
  download: <IconDownload />,
  settings: <IconGear />,
  history: <IconTag />,
  delete: <IconTrash />,
};

/**
 * The project's menu: a chevron beside its name in the app bar, with what is
 * done to the project as a whole (rename, copy, share, group, download,
 * delete). While it is open, a letter picks its entry.
 */
export function ProjectMenu(props: ProjectMenuAllows & { name: string; onPick: (a: Exclude<ProjectAction, "link">) => void }) {
  const { onPick } = props;
  const [open, setOpen] = useState(false);
  const [copyState, copy] = useCopy();
  const sections = projectMenu(props);

  const pick = (a: ProjectAction) => {
    if (a === "link") {
      // The menu says Copied for a moment, then closes; it stays to say that nothing was copied.
      void copy(location.origin + location.pathname).then((done) => done && setTimeout(() => setOpen(false), 700));
      return;
    }
    setOpen(false);
    onPick(a);
  };

  // A letter picks its entry while the menu is open (as R for Rename).
  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      const hit = pickedBy(sections, e);
      if (!hit) return;
      e.preventDefault();
      e.stopPropagation();
      pick(hit.action);
    };
    window.addEventListener("keydown", onKey, true);
    return () => window.removeEventListener("keydown", onKey, true);
  });

  const items: DropdownMenuOption[] = sections.flatMap((s, i): DropdownMenuOption[] => [
    ...(i ? [{ type: "divider" as const }] : []),
    ...s.map((e) => ({
      id: e.action,
      label: e.action === "link" && copyState !== "idle" ? COPY_WORDS[copyState] : e.label,
      icon: e.action !== "link" || copyState === "idle" ? ICONS[e.action] : copyState === "copied" ? <IconCheck /> : <IconClose />,
      variant: e.action === "delete" ? ("destructive" as const) : ("default" as const),
      hasCloseOnSelect: e.action !== "link",
      endContent: e.key ? <Kbd keys={e.key} /> : undefined,
      onClick: () => pick(e.action),
    })),
  ]);

  return (
    <DropdownMenu
      items={items}
      isMenuOpen={open}
      onOpenChange={setOpen}
      alignment="start"
      menuWidth={220}
      menuMaxHeight={480}
      renderTrigger={(trigger) => (
        <IconButton {...trigger} variant="ghost" size="sm" label={`${props.name}: project menu`} tooltip="Rename, copy, share, download…" icon={<IconChevronDown />} />
      )}
    />
  );
}
