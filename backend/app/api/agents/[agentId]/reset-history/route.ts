export const runtime = "nodejs";

import { store } from "@/lib/storage";
import { getWorkspaceUIBus } from "@/runtime/ui-bus";

export async function POST(
  req: Request,
  { params }: { params: Promise<{ agentId: string }> }
) {
  const { agentId } = await params;
  const trimmedAgentId = agentId?.trim();
  if (!trimmedAgentId) {
    return Response.json({ error: "Missing agentId" }, { status: 400 });
  }

  const body = (await req.json().catch(() => null)) as { workspaceId?: string } | null;
  const workspaceId = body?.workspaceId?.trim() ?? undefined;

  try {
    await store.resetAgentHistory({
      agentId: trimmedAgentId,
      workspaceId,
    });

    if (workspaceId) {
      getWorkspaceUIBus().emit(workspaceId, {
        event: "ui.db.write",
        data: {
          workspaceId,
          table: "agents",
          action: "update",
          recordId: trimmedAgentId,
        },
      });
    }

    return Response.json({ ok: true });
  } catch (e) {
    return Response.json(
      { error: e instanceof Error ? e.message : String(e) },
      { status: 400 }
    );
  }
}
