import { Alert, Button, Card, Center, PasswordInput, Stack, Text, TextInput, Title } from "@mantine/core";
import { useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { Link, useLocation, useNavigate } from "react-router-dom";
import { api, type S } from "../../api/client";
import { HOME, useAuth } from "../../auth";
import { Burgee, useSite } from "../../components/Brand";

export default function Login() {
  const [username, setU] = useState("");
  const [password, setP] = useState("");
  const [otp, setO] = useState("");
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  const { refresh, expired, clearExpired } = useAuth();
  const qc = useQueryClient();
  const { data: cfg } = useSite();
  const nav = useNavigate();
  const loc = useLocation();
  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setErr("");
    try {
      await api("/auth/csrf");
      const me = await api<S["Me"]>("/auth/login", { method: "POST", body: { username, password, otp } });
      clearExpired();
      qc.removeQueries({ predicate: (q) => q.queryKey[0] !== "me" && q.queryKey[0] !== "/config" });   // nothing from a previous user
      await refresh();
      // a temporary password must be replaced before anything else
      nav(me.must_change_password ? "/change-password" : ((loc.state as { from?: string } | null)?.from ?? HOME[me.role] ?? "/"));
    } catch (ex) {
      setErr(ex instanceof Error ? ex.message : "Login failed");
    } finally {
      setBusy(false);
    }
  };
  if (cfg?.auth_mode === "cognito") {
    // People sign in on the club website; this app only reads the token that page keeps for the tab.
    return (
      <Center pt="xl">
        <Card w="100%" maw={400} p="xl" shadow="md" withBorder>
          <Stack align="center">
            <Burgee height={56} />
            <Title order={3}>Sign in</Title>
            <Text size="sm" c="dimmed" ta="center">
              You sign in on the club website, in this same browser tab, then come back here. Pick the one that fits you.
            </Text>
            {expired && <Alert color="blue">Your sign-in ended. Please sign in again.</Alert>}
            {cfg.sign_in_links?.length
              ? cfg.sign_in_links.map((l, i) => (
                <Button key={l.url} component="a" href={l.url} fullWidth size="md" variant={i === 0 ? "filled" : "light"}>{l.label}</Button>
              ))
              : <Alert color="red">The club has not set a sign-in page yet (COGNITO_SIGN_IN_LINKS).</Alert>}
          </Stack>
        </Card>
      </Center>
    );
  }
  return (
    <Center pt="xl">
      <Card w="100%" maw={400} p="xl" shadow="md" withBorder>
        <form onSubmit={submit}>
          <Stack>
            <Stack align="center" gap={4}>
              <Burgee height={56} />
              <Title order={3}>Sign in</Title>
              <Text size="sm" c="dimmed">{cfg?.app_name}</Text>
            </Stack>
            {expired && !err && <Alert color="blue">Your session ended. Please sign in again.</Alert>}
            {err && (
              <Alert color="red">
                {err}
                <Text size="sm" mt={4}>
                  No account yet? <Link to="/crew/join">Create a crew account</Link>. Skippers can <Link to="/crew/join">request a login</Link>.
                </Text>
              </Alert>
            )}
            <TextInput label="Username" autoComplete="username" value={username} onChange={(e) => setU(e.currentTarget.value)} required />
            <PasswordInput label="Password" autoComplete="current-password" maxLength={256} value={password} onChange={(e) => setP(e.currentTarget.value)} required />
            {cfg?.require_2fa && (
              <TextInput label="Authentication code" description="6-digit code from your authenticator app" inputMode="numeric"
                autoComplete="one-time-code" value={otp} onChange={(e) => setO(e.currentTarget.value)} />
            )}
            <Button type="submit" loading={busy} fullWidth size="md">Log in</Button>
            <Text size="xs" c="dimmed" ta="center">Forgot your password? Ask the race committee or a site administrator to reset it.</Text>
            <Text size="sm" ta="center">New here? <Link to="/crew/join">Create a crew account</Link> or <Link to="/crew/join">request a skipper login</Link></Text>
          </Stack>
        </form>
      </Card>
    </Center>
  );
}
