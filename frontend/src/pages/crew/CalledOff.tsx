import { Badge, Text } from "@mantine/core";
import type { CalledOff as Off } from "../../lib/crew";

/** For a place or request whose race is not happening. The sign-up itself stays as it was. */
export function CalledOff({ off, boat }: { off?: Off; boat: string }) {
  if (!off) return null;
  const why = { boat: `${boat} is not sailing this.`, event: "This one has been called off.", over: "This series has finished." }[off];
  return <Text size="sm" fw={600}>{why} There is nothing you need to do.</Text>;
}

export function CalledOffBadge({ off }: { off?: Off }) {
  return off ? <Badge color="red" variant="light">{{ boat: "boat not sailing", event: "called off", over: "series finished" }[off]}</Badge> : null;
}
