export const runtime = "nodejs";

import { store } from "@/lib/storage";
import { getAgentRuntime } from "@/runtime/agent-runtime";
import { getWorkspaceUIBus } from "@/runtime/ui-bus";

export async function GET(
  _req: Request,
  { params }: { params: Promise<{ agentId: string }> }
) {
  const { agentId } = await params;
  const trimmedAgentId = agentId?.trim();
  if (!trimmedAgentId) {
    return Response.json({ error: "Missing agentId" }, { status: 400 });
  }

  const agent = await store.getAgent({ agentId: trimmedAgentId });
  return Response.json({
    agentId: agent.id,
    role: agent.role,
    llmHistory: agent.llmHistory,
  });
}

export async function DELETE(
  req: Request,
  { params }: { params: Promise<{ agentId: string }> }
) {
  const { agentId } = await params;
  const trimmedAgentId = agentId?.trim();
  if (!trimmedAgentId) {
    return Response.json({ error: "Missing agentId" }, { status: 400 });
  }

  const body = (await req.json().catch(() => null)) as { workspaceId?: string } | null;
  const workspaceId = body?.workspaceId?.trim();
  if (!workspaceId) {
    return Response.json({ error: "Missing workspaceId" }, { status: 400 });
  }

  try {
    const result = await store.deleteAgentSubtree({
      agentId: trimmedAgentId,
      workspaceId,
    });

    // Stop the in-memory runners for the deleted subtree (best-effort: the DB
    // rows are already gone, so any in-flight loop will self-idle, but we
    // dispose explicitly to free the map slots).
    const runtime = getAgentRuntime();
    for (const id of result.deletedAgentIds) {
      runtime.removeRunner(id);
    }

    getWorkspaceUIBus().emit(workspaceId, {
      event: "ui.agent.deleted",
      data: {
        workspaceId,
        rootAgentId: trimmedAgentId,
        agentIds: result.deletedAgentIds,
      },
    });

    return Response.json({ ok: true, deletedAgentIds: result.deletedAgentIds });
  } catch (e) {
    return Response.json(
      { error: e instanceof Error ? e.message : String(e) },
      { status: 400 }
    );
  }
}
