import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Crown, LogOut, ScrollText, Settings, Trash2, UserPlus, Users, Wallet } from "lucide-react";
import { type FormEvent, useState } from "react";
import { useNavigate, useSearchParams } from "react-router";
import { toast } from "sonner";
import { actionLabel, QueryError } from "@/components/common";
import { Button } from "@/components/ui/button";
import { ConfirmDialog, Dialog, DialogContent, Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/overlay";
import {
  Alert,
  Badge,
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
  Field,
  Input,
  PageHeader,
  Progress,
  Select,
  Skeleton,
  Textarea,
} from "@/components/ui/primitives";
import { api, errorMessage } from "@/lib/api";
import { useAuth, useWorkspace } from "@/lib/auth";
import { useDocumentTitle } from "@/lib/hooks";
import type { Member, Role, UsageSummary } from "@/lib/types";
import { formatBytes, formatDate, formatNumber } from "@/lib/utils";

const ROLE_HELP: Record<Role, string> = {
  owner: "Full control, including deleting the workspace.",
  admin: "Manage members, AI keys and knowledge bases.",
  editor: "Upload and manage documents and collections.",
  viewer: "Search and ask questions.",
};

function GeneralTab() {
  const { workspace, can } = useWorkspace();
  const { reload, user } = useAuth();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const [name, setName] = useState(workspace.name);
  const [description, setDescription] = useState(workspace.description);
  const [deleteOpen, setDeleteOpen] = useState(false);
  const [confirmName, setConfirmName] = useState("");
  const [password, setPassword] = useState("");
  const save = useMutation({
    mutationFn: () => api(`/api/workspaces/${workspace.id}`, { method: "PATCH", body: { name, description } }),
    onSuccess: async () => {
      await reload();
      toast.success("Workspace updated");
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const remove = useMutation({
    mutationFn: () => api(`/api/workspaces/${workspace.id}`, { method: "DELETE", body: { confirm_name: confirmName, password } }),
    onSuccess: async () => {
      setDeleteOpen(false);
      queryClient.removeQueries({ queryKey: ["ws", workspace.id] });
      await reload();
      toast.success("Workspace deleted");
      navigate("/app");
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const submit = (e: FormEvent) => {
    e.preventDefault();
    save.mutate();
  };
  return (
    <div className="grid gap-6 lg:grid-cols-2">
      <Card>
        <CardHeader>
          <CardTitle>Workspace details</CardTitle>
        </CardHeader>
        <CardContent>
          <form onSubmit={submit} className="space-y-4">
            <fieldset disabled={!can("admin")} className="space-y-4">
              <Field label="Name" htmlFor="ws-name-edit">
                <Input id="ws-name-edit" value={name} onChange={(e) => setName(e.target.value)} maxLength={120} required />
              </Field>
              <Field label="Description" htmlFor="ws-desc-edit">
                <Textarea id="ws-desc-edit" value={description} onChange={(e) => setDescription(e.target.value)} maxLength={2000} />
              </Field>
            </fieldset>
            {can("admin") && (
              <div className="flex justify-end">
                <Button type="submit" loading={save.isPending} disabled={!name.trim()}>
                  Save
                </Button>
              </div>
            )}
          </form>
        </CardContent>
      </Card>
      {can("owner") && (
        <Card className="border-red-200">
          <CardHeader>
            <CardTitle className="text-red-700">Delete workspace</CardTitle>
            <CardDescription>Permanently deletes every knowledge base, document, file, conversation and API key in this workspace.</CardDescription>
          </CardHeader>
          <CardContent>
            <Button variant="destructive" onClick={() => setDeleteOpen(true)}>
              <Trash2 /> Delete workspace
            </Button>
          </CardContent>
        </Card>
      )}
      <Dialog open={deleteOpen} onOpenChange={setDeleteOpen}>
        <DialogContent title="Delete this workspace?" description="This cannot be undone.">
          <form
            className="space-y-4"
            onSubmit={(e) => {
              e.preventDefault();
              remove.mutate();
            }}
          >
            <Field label={`Type “${workspace.name}” to confirm`} htmlFor="del-ws-name">
              <Input id="del-ws-name" value={confirmName} onChange={(e) => setConfirmName(e.target.value)} autoComplete="off" />
            </Field>
            <Field label="Your password" htmlFor="del-ws-pass">
              <Input id="del-ws-pass" type="password" autoComplete="current-password" value={password} onChange={(e) => setPassword(e.target.value)} />
            </Field>
            <input type="hidden" autoComplete="username" value={user?.email ?? ""} readOnly />
            <div className="flex justify-end">
              <Button type="submit" variant="destructive" loading={remove.isPending} disabled={confirmName !== workspace.name || !password}>
                Delete permanently
              </Button>
            </div>
          </form>
        </DialogContent>
      </Dialog>
    </div>
  );
}

function MembersTab() {
  const { workspace, can } = useWorkspace();
  const { user, reload } = useAuth();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const key = ["ws", workspace.id, "members"];
  const members = useQuery({ queryKey: key, queryFn: () => api<Member[]>(`/api/workspaces/${workspace.id}/members`) });
  const [email, setEmail] = useState("");
  const [role, setRole] = useState<Role>("viewer");
  const [removing, setRemoving] = useState<Member | null>(null);
  const [transferTo, setTransferTo] = useState<Member | null>(null);
  const refresh = () => queryClient.invalidateQueries({ queryKey: key });

  const add = useMutation({
    mutationFn: () => api(`/api/workspaces/${workspace.id}/members`, { body: { email: email.trim(), role } }),
    onSuccess: () => {
      setEmail("");
      refresh();
      toast.success("Member added");
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const changeRole = useMutation({
    mutationFn: (v: { m: Member; role: Role }) => api(`/api/workspaces/${workspace.id}/members/${v.m.id}`, { method: "PATCH", body: { role: v.role } }),
    onSuccess: () => {
      refresh();
      toast.success("Role updated");
    },
    onError: (e) => {
      refresh();
      toast.error(errorMessage(e));
    },
  });
  const remove = useMutation({
    mutationFn: (m: Member) => api(`/api/workspaces/${workspace.id}/members/${m.id}`, { method: "DELETE" }),
    onSuccess: async (_, m) => {
      setRemoving(null);
      if (m.user_id === user?.id) {
        await reload();
        toast.success("You left the workspace");
        navigate("/app");
      } else {
        refresh();
        toast.success("Member removed");
      }
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const transfer = useMutation({
    mutationFn: (m: Member) => api<{ message: string }>(`/api/workspaces/${workspace.id}/transfer-ownership`, { body: { user_id: m.user_id } }),
    onSuccess: async (r) => {
      setTransferTo(null);
      await reload();
      refresh();
      toast.success(r.message);
    },
    onError: (e) => toast.error(errorMessage(e)),
  });

  const assignable: Role[] = can("owner") ? ["admin", "editor", "viewer"] : ["editor", "viewer"];
  const canManage = (m: Member) => m.user_id !== user?.id && m.role !== "owner" && (can("owner") || (can("admin") && m.role !== "admin"));
  const me = members.data?.find((m) => m.user_id === user?.id);

  return (
    <div className="space-y-6">
      {can("admin") && (
        <Card>
          <CardHeader>
            <CardTitle>Add a member</CardTitle>
            <CardDescription>The person needs an account first. There are no email invitations.</CardDescription>
          </CardHeader>
          <CardContent>
            <form
              className="flex flex-col gap-2 sm:flex-row"
              onSubmit={(e) => {
                e.preventDefault();
                add.mutate();
              }}
            >
              <Input type="email" placeholder="colleague@example.com" value={email} onChange={(e) => setEmail(e.target.value)} aria-label="Member email" required />
              <Select value={role} onChange={(e) => setRole(e.target.value as Role)} className="sm:w-40" aria-label="Role">
                {assignable.map((r) => (
                  <option key={r} value={r} className="capitalize">
                    {r}
                  </option>
                ))}
              </Select>
              <Button type="submit" loading={add.isPending} disabled={!email.trim()}>
                <UserPlus /> Add
              </Button>
            </form>
            <p className="mt-2 text-xs text-slate-500">{ROLE_HELP[role]}</p>
          </CardContent>
        </Card>
      )}
      {members.isError && <QueryError error={members.error} onRetry={() => members.refetch()} />}
      {members.isLoading ? (
        <Skeleton className="h-40" />
      ) : (
        <Card>
          <ul className="divide-y divide-slate-100">
            {members.data?.map((m) => (
              <li key={m.id} className="flex flex-col gap-2 px-4 py-3 sm:flex-row sm:items-center">
                <div className="min-w-0 flex-1">
                  <p className="truncate font-medium text-slate-900">
                    {m.full_name || m.email}
                    {m.user_id === user?.id && <span className="ml-1 text-xs font-normal text-slate-500">(you)</span>}
                  </p>
                  <p className="truncate text-xs text-slate-500">
                    {m.email} · joined {formatDate(m.created_at)}
                  </p>
                </div>
                <div className="flex items-center gap-2">
                  {canManage(m) ? (
                    <Select
                      value={m.role}
                      onChange={(e) => changeRole.mutate({ m, role: e.target.value as Role })}
                      className="h-8 w-32"
                      aria-label={`Role for ${m.email}`}
                    >
                      {Array.from(new Set([m.role, ...assignable])).map((r) => (
                        <option key={r} value={r}>
                          {r}
                        </option>
                      ))}
                    </Select>
                  ) : (
                    <Badge tone={m.role === "owner" ? "indigo" : "neutral"} className="capitalize">
                      {m.role === "owner" && <Crown />} {m.role}
                    </Badge>
                  )}
                  {can("owner") && m.user_id !== user?.id && (
                    <Button variant="ghost" size="sm" onClick={() => setTransferTo(m)} title="Make this member the owner">
                      <Crown /> <span className="sr-only sm:not-sr-only">Make owner</span>
                    </Button>
                  )}
                  {canManage(m) && (
                    <Button variant="ghost" size="icon" aria-label={`Remove ${m.email}`} onClick={() => setRemoving(m)}>
                      <Trash2 />
                    </Button>
                  )}
                </div>
              </li>
            ))}
          </ul>
        </Card>
      )}
      {me && me.role !== "owner" && (
        <Button variant="outline" onClick={() => setRemoving(me)}>
          <LogOut /> Leave workspace
        </Button>
      )}
      <ConfirmDialog
        open={removing !== null}
        onOpenChange={(o) => !o && setRemoving(null)}
        title={removing?.user_id === user?.id ? "Leave this workspace?" : "Remove member?"}
        description={
          removing?.user_id === user?.id
            ? "You will lose access to its knowledge bases and conversations."
            : `${removing?.email} will lose access immediately. Documents they uploaded stay in the workspace.`
        }
        confirmLabel={removing?.user_id === user?.id ? "Leave" : "Remove"}
        loading={remove.isPending}
        onConfirm={() => removing && remove.mutate(removing)}
      />
      <ConfirmDialog
        open={transferTo !== null}
        onOpenChange={(o) => !o && setTransferTo(null)}
        title="Transfer ownership?"
        description={`${transferTo?.email} becomes the owner. You become an administrator and can no longer delete the workspace.`}
        confirmLabel="Transfer"
        loading={transfer.isPending}
        onConfirm={() => transferTo && transfer.mutate(transferTo)}
      />
    </div>
  );
}

function UsageTab() {
  const { workspace } = useWorkspace();
  const usage = useQuery({ queryKey: ["ws", workspace.id, "usage"], queryFn: () => api<UsageSummary>(`/api/workspaces/${workspace.id}/usage`) });
  if (usage.isError) return <QueryError error={usage.error} onRetry={() => usage.refetch()} />;
  if (!usage.data) return <Skeleton className="h-64" />;
  const u = usage.data;
  const fmt = (n: number, unit: string) => (unit === "bytes" ? formatBytes(n) : `${formatNumber(n)} ${unit}`);
  return (
    <div className="space-y-6">
      <Card>
        <CardHeader>
          <CardTitle>Quotas</CardTitle>
          <CardDescription>Limits are set by the server operator. You are warned at {Math.round(u.warning_ratio * 100)}%.</CardDescription>
        </CardHeader>
        <CardContent className="space-y-5">
          {u.metrics.map((m) => (
            <div key={m.key}>
              <div className="mb-1.5 flex items-baseline justify-between gap-3 text-sm">
                <span className="font-medium text-slate-800">
                  {m.label} <span className="font-normal text-slate-400">({m.period})</span>
                </span>
                <span className={m.exceeded ? "text-red-600" : m.warning ? "text-amber-700" : "text-slate-600"}>
                  {fmt(m.used, m.unit)} / {fmt(m.limit, m.unit)}
                </span>
              </div>
              <Progress value={m.ratio} label={m.label} tone={m.exceeded ? "red" : m.warning ? "amber" : "indigo"} />
            </div>
          ))}
        </CardContent>
      </Card>
      <Card>
        <CardHeader>
          <CardTitle>Totals this month</CardTitle>
        </CardHeader>
        <CardContent>
          <dl className="grid gap-3 text-sm sm:grid-cols-3">
            {Object.entries(u.totals).map(([k, v]) => (
              <div key={k} className="rounded-lg bg-slate-50 p-3">
                <dt className="text-xs text-slate-500">{k.replace(/_/g, " ")}</dt>
                <dd className="mt-0.5 text-lg font-semibold tabular-nums text-slate-900">{formatNumber(v)}</dd>
              </div>
            ))}
          </dl>
        </CardContent>
      </Card>
      <Alert tone="info" title="Billing">
        <span className="flex items-start gap-2">
          <Wallet className="mt-0.5 size-4 shrink-0" /> {u.billing.message}
        </span>
      </Alert>
    </div>
  );
}

interface AuditItem {
  id: string;
  action: string;
  actor_email: string | null;
  target_type: string | null;
  target_id: string | null;
  details: Record<string, unknown>;
  ip_address: string | null;
  created_at: string;
}

function AuditTab() {
  const { workspace } = useWorkspace();
  const [page, setPage] = useState(0);
  const events = useQuery({
    queryKey: ["ws", workspace.id, "audit", page],
    queryFn: () => api<{ total: number; items: AuditItem[] }>(`/api/workspaces/${workspace.id}/audit-events?limit=50&offset=${page * 50}`),
  });
  if (events.isError) return <QueryError error={events.error} onRetry={() => events.refetch()} />;
  if (!events.data) return <Skeleton className="h-64" />;
  const total = events.data.total;
  return (
    <div className="space-y-3">
      <div className="overflow-x-auto rounded-xl border border-slate-200 bg-white">
        <table className="w-full min-w-[640px] text-sm">
          <thead className="border-b border-slate-200 bg-slate-50 text-left text-xs uppercase tracking-wide text-slate-500">
            <tr>
              <th className="px-4 py-2 font-medium">When</th>
              <th className="px-4 py-2 font-medium">Who</th>
              <th className="px-4 py-2 font-medium">Action</th>
              <th className="px-4 py-2 font-medium">Details</th>
              <th className="px-4 py-2 font-medium">IP</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100">
            {events.data.items.map((e) => (
              <tr key={e.id} className="align-top">
                <td className="whitespace-nowrap px-4 py-2 text-slate-500">{formatDate(e.created_at)}</td>
                <td className="px-4 py-2">{e.actor_email ?? "—"}</td>
                <td className="px-4 py-2">
                  <span className="font-medium text-slate-800">{actionLabel(e.action)}</span>
                  <span className="block text-xs text-slate-400">{e.action}</span>
                </td>
                <td className="max-w-xs break-words px-4 py-2 text-xs text-slate-500">
                  {Object.entries(e.details ?? {})
                    .map(([k, v]) => `${k}: ${typeof v === "object" ? JSON.stringify(v) : String(v)}`)
                    .join(" · ") || "—"}
                </td>
                <td className="px-4 py-2 text-xs text-slate-500">{e.ip_address ?? "—"}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {total > 50 && (
        <div className="flex justify-end gap-2">
          <Button variant="outline" size="sm" disabled={page === 0} onClick={() => setPage((p) => p - 1)}>
            Previous
          </Button>
          <Button variant="outline" size="sm" disabled={(page + 1) * 50 >= total} onClick={() => setPage((p) => p + 1)}>
            Next
          </Button>
        </div>
      )}
    </div>
  );
}

export default function WorkspaceSettingsPage() {
  useDocumentTitle("Workspace settings");
  const { workspace, can } = useWorkspace();
  const [params, setParams] = useSearchParams();
  const tabs = ["general", "members", "usage", ...(can("admin") ? ["audit"] : [])];
  const tab = tabs.includes(params.get("tab") ?? "") ? params.get("tab")! : "general";
  return (
    <>
      <PageHeader title="Workspace settings" description={`${workspace.name} · your role: ${workspace.role} — ${ROLE_HELP[workspace.role]}`} />
      <Tabs value={tab} onValueChange={(t) => setParams({ tab: t }, { replace: true })}>
        <TabsList>
          <TabsTrigger value="general">
            <Settings /> General
          </TabsTrigger>
          <TabsTrigger value="members">
            <Users /> Members
          </TabsTrigger>
          <TabsTrigger value="usage">
            <Wallet /> Usage
          </TabsTrigger>
          {can("admin") && (
            <TabsTrigger value="audit">
              <ScrollText /> Audit log
            </TabsTrigger>
          )}
        </TabsList>
        <TabsContent value="general">
          <GeneralTab />
        </TabsContent>
        <TabsContent value="members">
          <MembersTab />
        </TabsContent>
        <TabsContent value="usage">
          <UsageTab />
        </TabsContent>
        {can("admin") && (
          <TabsContent value="audit">
            <AuditTab />
          </TabsContent>
        )}
      </Tabs>
    </>
  );
}
