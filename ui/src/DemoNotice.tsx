import { useEffect, useState } from "react";
import { Button } from "@astryxdesign/core/Button";
import { Text } from "@astryxdesign/core/Text";
import { VStack } from "@astryxdesign/core/VStack";
import { onNeedsServer, SNAPSHOT } from "./snapshot";
import { AppDialog } from "./ui/AppDialog";

/**
 * On a published workbench (snapshot.ts): what someone sees when they try
 * what only a server can do. It says what this page is, and where to get one
 * that does everything.
 */
export function DemoNotice() {
  const [what, setWhat] = useState<string | null>(null);
  useEffect(() => {
    if (!SNAPSHOT) return;
    onNeedsServer(setWhat);
    return () => onNeedsServer(null);
  }, []);
  if (!SNAPSHOT || what === null) return null;
  return (
    <AppDialog
      title="This is a read-only demo"
      onClose={() => setWhat(null)}
      footer={
        <>
          <Button variant="ghost" label="Keep looking around" onClick={() => setWhat(null)} />
          <Button variant="primary" label="Run exuvia yourself" href={SNAPSHOT.docs} target="_blank" />
        </>
      }
    >
      <VStack gap={3}>
        <Text weight="semibold">{what} needs exuvia running.</Text>
        <Text>
          You are looking at a real project&apos;s workbench, saved as plain files with no server behind it. The graph, the code, the data and the
          views are all here to explore.
        </Text>
        <Text>To run nodes, change code, write SQL or work with an agent, run exuvia on your own computer. It takes one command.</Text>
      </VStack>
    </AppDialog>
  );
}
