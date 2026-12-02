import { useMutation, useQueryClient } from "@tanstack/react-query";
import { FolderTree, Lock, Pencil, Plus, Trash2, Users } from "lucide-react";
import { type FormEvent, useState } from "react";
import { toast } from "sonner";
import { QueryError } from "@/components/common";
import { Button } from "@/components/ui/button";
import { ConfirmDialog, Dialog, DialogContent } from "@/components/ui/overlay";
import { Badge, EmptyState, Field, Input, Select, Skeleton, Textarea } from "@/components/ui/primitives";
import { api, errorMessage } from "@/lib/api";
import { useAuth, useWorkspace } from "@/lib/auth";
import { useCollections } from "@/lib/hooks";
import type { Collection, KnowledgeBase } from "@/lib/types";
import { pluralize } from "@/lib/utils";

const VISIBILITY = {
  workspace: { label: "Everyone in workspace", icon: Users, tone: "green" as const },
  editors: { label: "Editors and above", icon: Users, tone: "amber" as const },
  private: { label: "Only creator and admins", icon: Lock, tone: "red" as const },
};

function CollectionDialog({ kb, collection, onClose }: { kb: KnowledgeBase; collection: Collection | null; onClose: () => void }) {
  const { id, path } = useWorkspace();
  const queryClient = useQueryClient();
  const [name, setName] = useState(collection?.name ?? "");
  const [description, setDescription] = useState(collection?.description ?? "");
  const [visibility, setVisibility] = useState<Collection["visibility"]>(collection?.visibility ?? "workspace");
  const save = useMutation({
    mutationFn: () =>
      collection
        ? api(path(`/collections/${collection.id}`), { method: "PATCH", body: { name, description, visibility } })
        : api(path(`/knowledge-bases/${kb.id}/collections`), { body: { name, description, visibility } }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["ws", id] });
      toast.success(collection ? "Collection updated" : "Collection created");
      onClose();
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const submit = (e: FormEvent) => {
    e.preventDefault();
    save.mutate();
  };
  return (
    <Dialog open onOpenChange={(o) => !o && onClose()}>
      <DialogContent title={collection ? "Edit collection" : "New collection"}>
        <form onSubmit={submit} className="space-y-4">
          <Field label="Name" htmlFor="col-name">
            <Input id="col-name" value={name} onChange={(e) => setName(e.target.value)} maxLength={120} required autoFocus />
          </Field>
          <Field label="Description" htmlFor="col-desc">
            <Textarea id="col-desc" value={description} onChange={(e) => setDescription(e.target.value)} maxLength={2000} />
          </Field>
          <Field
            label="Who can see documents in this collection"
            htmlFor="col-vis"
            hint="Applies to listings, search, chat answers and file downloads."
          >
            <Select id="col-vis" value={visibility} onChange={(e) => setVisibility(e.target.value as Collection["visibility"])}>
              {Object.entries(VISIBILITY).map(([v, info]) => (
                <option key={v} value={v}>
                  {info.label}
                </option>
              ))}
            </Select>
          </Field>
          <div className="flex justify-end">
            <Button type="submit" loading={save.isPending} disabled={!name.trim()}>
              Save
            </Button>
          </div>
        </form>
      </DialogContent>
    </Dialog>
  );
}

export function CollectionsTab({ kb }: { kb: KnowledgeBase }) {
  const { id, path, can } = useWorkspace();
  const { user } = useAuth();
  const queryClient = useQueryClient();
  const collections = useCollections(kb.id);
  const [editing, setEditing] = useState<Collection | "new" | null>(null);
  const [deleting, setDeleting] = useState<Collection | null>(null);

  const remove = useMutation({
    mutationFn: (c: Collection) => api(path(`/collections/${c.id}`), { method: "DELETE" }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["ws", id] });
      toast.success("Collection deleted");
      setDeleting(null);
    },
    onError: (e) => toast.error(errorMessage(e)),
  });

  const canManage = (c: Collection) => can("admin") || (can("editor") && (c.created_by === user?.id || c.visibility !== "private"));

  return (
    <div className="space-y-4">
      <div className="flex items-center justify-between gap-4">
        <p className="text-sm text-slate-500">Collections group documents inside this knowledge base and control who can see them.</p>
        {can("editor") && (
          <Button onClick={() => setEditing("new")}>
            <Plus /> New collection
          </Button>
        )}
      </div>
      {collections.isError && <QueryError error={collections.error} onRetry={() => collections.refetch()} />}
      {collections.isLoading ? (
        <Skeleton className="h-32" />
      ) : collections.data?.length === 0 ? (
        <EmptyState icon={<FolderTree />} title="No collections" description="Documents without a collection are visible to everyone in the workspace." />
      ) : (
        <ul className="grid gap-3 sm:grid-cols-2">
          {collections.data?.map((c) => {
            const vis = VISIBILITY[c.visibility];
            return (
              <li key={c.id} className="rounded-xl border border-slate-200 bg-white p-4">
                <div className="flex items-start justify-between gap-2">
                  <div className="min-w-0">
                    <h3 className="truncate font-medium text-slate-900">{c.name}</h3>
                    <p className="mt-0.5 text-sm text-slate-500">{c.description || "No description"}</p>
                  </div>
                  {canManage(c) && (
                    <div className="flex shrink-0">
                      <Button variant="ghost" size="icon" aria-label={`Edit ${c.name}`} onClick={() => setEditing(c)}>
                        <Pencil />
                      </Button>
                      <Button variant="ghost" size="icon" aria-label={`Delete ${c.name}`} onClick={() => setDeleting(c)}>
                        <Trash2 />
                      </Button>
                    </div>
                  )}
                </div>
                <div className="mt-3 flex items-center gap-2 text-xs text-slate-500">
                  <Badge tone={vis.tone}>
                    <vis.icon /> {vis.label}
                  </Badge>
                  <span>{pluralize(c.document_count ?? 0, "document")}</span>
                </div>
              </li>
            );
          })}
        </ul>
      )}
      {editing && <CollectionDialog kb={kb} collection={editing === "new" ? null : editing} onClose={() => setEditing(null)} />}
      <ConfirmDialog
        open={deleting !== null}
        onOpenChange={(o) => !o && setDeleting(null)}
        title="Delete collection?"
        description={
          (deleting?.document_count ?? 0) > 0
            ? "This collection still contains documents. Move or delete them first; deleting it would change who can see them."
            : `“${deleting?.name}” will be deleted.`
        }
        loading={remove.isPending}
        onConfirm={() => deleting && remove.mutate(deleting)}
      />
    </div>
  );
}
