/**
 * History and versions: every save kept (from the workbench and from a file
 * changed on disk), a node's History tab, a tag, going back to it, and
 * `exuvia mirror` copying the history into git. Everything on screen is real:
 * `uvx exuvia` in bash (help/tools/terminal.py) and git.
 */
import { execFileSync, spawn } from "node:child_process";
import fs from "node:fs";
import path from "node:path";

const DOCS = "exuvia.run/docs/execution-model";
const APP = "http://127.0.0.1:7420/";

export default async function film(s, { stage }) {
  const home = stage;
  const project = path.join(home, "my-research");
  execFileSync("uvx", ["exuvia", "init", "my-research"], { cwd: home, stdio: "ignore" });
  // The workbench is started off camera: this video is about what it keeps, not how it starts.
  const server = spawn("uvx", ["exuvia", "serve", "my-research"], { cwd: home, stdio: "ignore" });
  s.children.push(server);

  const card = await s.card({ kicker: "Tutorial", title: "History and versions", url: DOCS, art: "mark" });
  const shell = await s.terminal({ port: 7432, home, title: "~" });

  const find = (file, text) => {
    const lines = fs.readFileSync(path.join(project, file), "utf8").split("\n");
    for (let i = 0; i < lines.length; i++) {
      const col = lines[i].indexOf(text);
      if (col >= 0) return [i + 1, col];
    }
    throw new Error(`"${text}" is not in ${file}`);
  };

  const app = await s.newPage(APP);
  const node = (name) => app.locator(`.react-flow__node[data-id="${name}"]`);
  const tab = (name) => app.getByRole("tablist", { name: /code, data, runs/ }).getByRole("tab", { name: new RegExp(`^${name}`) });
  const editor = () => app.locator(".cm-editor").first();
  const save = () => s.shortcut("Control+s", 900);
  // Replaces the text `from` in a node's file with `to`, by selecting it in the editor and typing.
  const retype = async (file, from, to) => {
    const [line, col] = find(file, from);
    await s.selectCode([line, col], [line, col + from.length], editor());
    await s.type(to, { cps: 12 });
  };
  const sidePanel = (name) => app.getByRole("tab", { name, exact: true }).last();
  await node("hello").waitFor();

  await s.show(card);
  s.start();
  await s.beat("intro");

  // ---- every save is kept ---------------------------------------------------
  await s.show(app);
  await s.beat("edit", async () => {
    await s.click(node("hello"), { dx: 0.3, on: "a small node" });
    await editor().waitFor();
    await s.said("a fourth", { lead: 0.8 });
    // One selection: find() reads the file on disk, which has no unsaved edits.
    await retype("nodes/hello.py", '[1, 2, 3], "y": [1, 4, 9]', '[1, 2, 3, 4], "y": [1, 4, 9, 16]');
    await save();
  });
  await s.show(shell.page);
  await s.beat("disk", async () => {
    await s.said("In your own", { lead: 1 });
    await shell.run("sed -i 's/a tiny table/a table of squares/' my-research/nodes/hello.py");
  });
  await s.show(app);
  await s.beat("history", async () => {
    await s.click(tab("History"), { on: "history" });
    await s.hover(app.getByText("file on disk").first(), 0.8, { on: "how each one" });
  });
  await s.beat("diff", async () => {
    const panel = app.getByRole("tabpanel").last();
    await s.click(panel.getByText("workbench", { exact: true }).first(), { on: "Pick one" });
    await s.click(app.getByRole("combobox").filter({ hasText: "vs previous" }).first(), { on: "compare it" });
    await s.click(app.getByRole("option", { name: /vs current/ }).first());
    await s.wait(1);
  });

  // ---- a tag ------------------------------------------------------------------
  await s.beat("tag", async () => {
    await s.click(sidePanel("History"));
    await s.click(app.getByText("Tags", { exact: true }).last());
    await s.click(app.getByRole("button", { name: /New tag/ }), { on: "give this version" });
    const dialog = app.getByRole("dialog");
    await s.click(dialog.getByRole("textbox").first());
    await s.type("v1", { cps: 10 });
    await s.click(dialog.getByRole("textbox").nth(1));
    await s.type("Four squares", { cps: 18 });
    await s.click(dialog.getByRole("button", { name: "Tag", exact: true }));
    await app.getByText("v1", { exact: true }).first().waitFor();
  });
  await s.beat("change", async () => {
    // A new tag opens beside the code in place of the graph.
    await s.click(app.getByRole("tab", { name: /^Graph/ }).first());
    await s.click(node("hello"), { dx: 0.3 });
    await s.click(tab("Code"));
    await editor().waitFor();
    const [line, col] = find("nodes/hello.py", "16]");
    await s.clickCode(line, col + 3);
    await s.type(', "z": [1, 8, 27, 64]', { cps: 14 });
    await save();
    if (!fs.readFileSync(path.join(project, "nodes/hello.py"), "utf8").includes('"z"')) throw new Error("the cubes didn't land");
  });

  // ---- go back -------------------------------------------------------------------
  await s.beat("compare", async () => {
    await s.click(app.getByText("v1", { exact: true }).first(), { on: "Open the tag" });
    await s.wait(0.8);
    await s.hover(app.getByText("changed", { exact: true }).first(), 1);
  });
  await s.beat("restore", async () => {
    await s.click(app.getByRole("button", { name: "Restore this version" }));
    const confirm = app.getByRole("dialog").or(app.getByRole("alertdialog")).first();
    await confirm.waitFor();
    await s.wait(0.6);
    await s.click(confirm.getByRole("button", { name: /^Restore/ }).last());
    await s.wait(1.5);
    if (fs.readFileSync(path.join(project, "nodes/hello.py"), "utf8").includes('"z"')) throw new Error("the restore didn't land");
  });

  // ---- git ----------------------------------------------------------------------------
  await s.show(shell.page);
  await s.beat("mirror", async () => {
    await shell.run("clear", { cps: 30 });
    await s.said("exuvia mirror", { lead: 0.4 });
    await shell.run("uvx exuvia mirror research-code --project my-research", { cps: 22 });
  });
  await s.beat("gitlog", async () => {
    await shell.run("cd research-code && git log --oneline --decorate", { cps: 20 });
  });

  const end = await s.card({ kicker: "Build and ship data apps with AI", title: "Go ahead, change something.", url: "exuvia.run" });
  await s.show(end);
  await s.beat("outro");
}
