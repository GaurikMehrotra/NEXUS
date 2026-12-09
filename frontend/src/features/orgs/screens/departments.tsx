"use client";

import { useState, type FormEvent } from "react";

import { PageHeader } from "@/components/layout/page-header";
import { Alert } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { errorMessage } from "@/lib/api/client";

import {
  useCreateDepartment,
  useDeleteDepartment,
  useDepartments,
  useRenameDepartment,
  type Department,
} from "../api";
import { useCurrentOrg } from "../org-provider";
import { ListState } from "./shared";

function DepartmentRow({ orgId, department, canEdit }: { orgId: string; department: Department; canEdit: boolean }) {
  const rename = useRenameDepartment(orgId);
  const remove = useDeleteDepartment(orgId);
  const [editing, setEditing] = useState(false);
  const [name, setName] = useState(department.name);
  const error = rename.error ?? remove.error;

  async function save(event: FormEvent) {
    event.preventDefault();
    const ok = await rename.mutateAsync({ id: department.id, name: name.trim() }).then(() => true, () => false);
    if (ok) setEditing(false);
  }

  return (
    <li className="flex flex-col gap-2 border-b px-4 py-3 last:border-0">
      <div className="flex items-center justify-between gap-3">
        {editing ? (
          <form onSubmit={save} className="flex flex-1 gap-2" aria-label={`Rename ${department.name}`}>
            <Input value={name} maxLength={80} required aria-label="Department name" onChange={(e) => setName(e.target.value)} />
            <Button type="submit" size="sm" disabled={rename.isPending || !name.trim()}>
              Save
            </Button>
            <Button type="button" size="sm" variant="outline" onClick={() => setEditing(false)}>
              Cancel
            </Button>
          </form>
        ) : (
          <span className="font-medium">{department.name}</span>
        )}
        {canEdit && !editing ? (
          <div className="flex gap-2">
            <Button size="sm" variant="outline" onClick={() => setEditing(true)} aria-label={`Rename ${department.name}`}>
              Rename
            </Button>
            <Button
              size="sm"
              variant="outline"
              disabled={remove.isPending}
              aria-label={`Delete ${department.name}`}
              onClick={() => {
                if (window.confirm(`Delete ${department.name}? Its members stay in the organization with no department.`)) {
                  remove.mutate(department.id);
                }
              }}
            >
              Delete
            </Button>
          </div>
        ) : null}
      </div>
      {error ? <Alert tone="danger">{errorMessage(error)}</Alert> : null}
    </li>
  );
}

export function DepartmentsPage() {
  const org = useCurrentOrg();
  const departments = useDepartments(org.id);
  const create = useCreateDepartment(org.id);
  const [name, setName] = useState("");

  async function submit(event: FormEvent) {
    event.preventDefault();
    const ok = await create.mutateAsync(name.trim()).then(() => true, () => false);
    if (ok) setName("");
  }

  return (
    <>
      <PageHeader title="Departments" description="Organize members into departments. A member belongs to at most one." />
      {org.isAdmin ? (
        <Card className="mb-6 max-w-xl">
          <CardContent>
            <form onSubmit={submit} className="flex gap-2" aria-label="New department">
              <Input value={name} maxLength={80} required placeholder="New department name" aria-label="New department name" onChange={(e) => setName(e.target.value)} />
              <Button type="submit" disabled={create.isPending || !name.trim()}>
                Add
              </Button>
            </form>
            {create.error ? <Alert tone="danger" className="mt-3">{errorMessage(create.error)}</Alert> : null}
          </CardContent>
        </Card>
      ) : null}
      <ListState query={departments} empty="No departments yet.">
        <Card className="max-w-xl">
          <ul data-testid="departments-list">
            {departments.items.map((d) => (
              <DepartmentRow key={d.id} orgId={org.id} department={d} canEdit={org.isAdmin} />
            ))}
          </ul>
        </Card>
      </ListState>
    </>
  );
}
