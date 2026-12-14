// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { Alert, Button, Spin } from "antd";
import { ArrowLeft } from "lucide-react";
import { useParams, useRouter, useSearchParams } from "next/navigation";
import { TaskView } from "@/components/evolution/TaskView";
import {
  useEvolutionText,
  useEvolutionAccess,
} from "@/hooks/evolution/useEvolution";
export default function EvolutionDetail() {
  const { id } = useParams();
  const router = useRouter();
  const params = useSearchParams();
  const from = params.get("from");
  const candidateId = Number(params.get("candidate"));
  const access = useEvolutionAccess();
  const e = useEvolutionText();
  if (!access.ready) return <Spin />;
  if (!access.center) return <Alert type="error" title={e("forbidden")} />;
  return (
    <div className="p-6">
      <Button
        type="link"
        className="mb-4 !pl-0"
        icon={<ArrowLeft size={15} />}
        onClick={() => router.push("/evolution" + (from ? "?" + from : ""))}
      >
        {e("back")}
      </Button>
      {Number(id) > 0 ? (
        <TaskView
          key={access.scope.join(":") + id}
          id={Number(id)}
          resume={
            candidateId
              ? { candidateId, setId: Number(params.get("set")) || undefined }
              : undefined
          }
        />
      ) : (
        <Alert type="warning" title={e("missing")} />
      )}
    </div>
  );
}
