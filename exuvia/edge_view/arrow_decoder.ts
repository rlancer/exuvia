/**
 * Optional Arrow IPC decoder, only imported when a published view uses Arrow
 * format or imports `apache-arrow` directly.
 */
import { tableFromIPC } from "apache-arrow";
import type { Table } from "./sdk";

export function decodeArrow(bytes: Uint8Array): Table {
  return tableFromIPC(bytes) as unknown as Table;
}
