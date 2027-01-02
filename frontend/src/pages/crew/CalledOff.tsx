import { Badge, Text } from "@mantine/core";
import type { CalledOff as Off } from "../../lib/crew";

/** For a place or request whose race is not happening. The sign-up itself stays as it was. */
export function CalledOff({ off, boat }: { off?: Off; boat: string }) {
  if (!off) return null;
  return <Text size="sm" fw={600}>{off === "boat" ? `${boat} is not sailing this. There is nothing you need to do.` : "This one has been called off. There is nothing you need to do."}</Text>;
}

export function CalledOffBadge({ off }: { off?: Off }) {
  return off ? <Badge color="red" variant="light">{off === "boat" ? "boat not sailing" : "called off"}</Badge> : null;
}
