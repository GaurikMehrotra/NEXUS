"use client";

import { useRouter } from "next/navigation";

import { PageHeader } from "@/components/layout/page-header";
import { Card, CardContent } from "@/components/ui/card";

import { CreateOrganizationForm } from "../create-organization";
import { useOrgs } from "../org-provider";

export function NewOrganizationPage() {
  const { select } = useOrgs();
  const router = useRouter();
  return (
    <>
      <PageHeader title="New organization" description="You become its owner." />
      <Card className="max-w-xl">
        <CardContent>
          <CreateOrganizationForm
            onCreated={(id) => {
              select(id);
              router.push("/members");
            }}
          />
        </CardContent>
      </Card>
    </>
  );
}
