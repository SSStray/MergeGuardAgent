"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import { Check, CheckCircle2, Clock3, FileText, Send, ShieldAlert, X } from "lucide-react";

import { platformGet, platformPost } from "@/lib/api";
import { PageTitle, PrimaryButton } from "@/components/ui/card";

type PlatformRepo = {
  id: string;
  owner: string;
  name: string;
  fullName: string;
};

type PlatformActionDraft = {
  id: string;
  repositoryId: string;
  draftType: string;
  targetType: string;
  targetNumber?: number | null;
  title: string;
  content: string;
  riskLevel: string;
  contentHash: string;
  status: string;
  executionResultJson?: string | null;
  createdAt: string;
  decidedAt?: string | null;
};

type PlatformAuditLog = {
  id: string;
  action: string;
  status: string;
  targetType?: string | null;
  targetId?: string | null;
  createdAt: string;
};

const statusMeta: Record<string, { label: string; className: string }> = {
  PENDING_CONFIRMATION: { label: "等待人工审批", className: "bg-amber-50 text-amber-800 border-amber-200" },
  APPROVED_AND_EXECUTED: { label: "已审批并执行", className: "bg-emerald-50 text-emerald-700 border-emerald-200" },
  EXECUTION_FAILED: { label: "外部执行失败", className: "bg-rose-50 text-rose-700 border-rose-200" },
  REJECTED: { label: "已驳回", className: "bg-slate-100 text-slate-600 border-slate-200" },
  CANCELLED: { label: "已取消", className: "bg-slate-100 text-slate-600 border-slate-200" }
};

export default function ActionDraftsPage() {
  const [repos, setRepos] = useState<PlatformRepo[]>([]);
  const [repoId, setRepoId] = useState("");
  const [drafts, setDrafts] = useState<PlatformActionDraft[]>([]);
  const [audits, setAudits] = useState<PlatformAuditLog[]>([]);
  const [title, setTitle] = useState("PR 审查意见草稿");
  const [targetNumber, setTargetNumber] = useState("1");
  const [content, setContent] = useState("");
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  const load = useCallback(async (repo: string) => {
    if (!repo) return;
    setErrorMsg(null);
    const [draftItems, auditItems] = await Promise.all([
      platformGet<PlatformActionDraft[]>(`/api/v1/repos/${repo}/drafts`).catch((err) => {
        setErrorMsg(err instanceof Error ? err.message : "加载草稿失败，请先登录 Java 控制面获取 JWT");
        return [];
      }),
      platformGet<PlatformAuditLog[]>(`/api/v1/repos/${repo}/audit-logs`).catch(() => [])
    ]);
    setDrafts(draftItems);
    setAudits(auditItems);
  }, []);

  useEffect(() => {
    platformGet<PlatformRepo[]>("/api/v1/repos")
      .then((items) => {
        setRepos(items);
        const firstId = items[0]?.id || "";
        setRepoId(firstId);
        if (firstId) return load(firstId);
      })
      .catch(() => setRepos([]));
  }, [load]);

  async function createDraft() {
    if (!repoId || !content.trim()) return;
    setLoading(true);
    setErrorMsg(null);
    try {
      await platformPost<PlatformActionDraft>(`/api/v1/repos/${repoId}/drafts`, {
        draftType: "pr_comment",
        targetType: "pull_request",
        targetNumber: Number(targetNumber) || 1,
        title: title.trim() || "PR 审查意见草稿",
        content,
        riskLevel: "medium"
      });
      setContent("");
      await load(repoId);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "创建草稿失败");
    } finally {
      setLoading(false);
    }
  }

  async function approveDraft(draft: PlatformActionDraft) {
    setLoading(true);
    setErrorMsg(null);
    try {
      await platformPost<PlatformActionDraft>(`/api/v1/drafts/${draft.id}/approve`, {
        contentHash: draft.contentHash,
        comment: "Approved via control plane UI"
      });
      await load(repoId);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "审批执行失败");
    } finally {
      setLoading(false);
    }
  }

  async function decideDraft(id: string, action: "reject" | "cancel") {
    setLoading(true);
    setErrorMsg(null);
    try {
      await platformPost<PlatformActionDraft>(`/api/v1/drafts/${id}/${action}`, action === "reject" ? { comment: "Rejected in UI" } : {});
      await load(repoId);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "操作失败");
    } finally {
      setLoading(false);
    }
  }

  const pendingCount = useMemo(() => drafts.filter((d) => d.status === "PENDING_CONFIRMATION").length, [drafts]);
  const executedCount = useMemo(() => drafts.filter((d) => d.status === "APPROVED_AND_EXECUTED").length, [drafts]);

  return (
    <>
      <PageTitle
        title="控制面安全草稿与审批回写"
        description="所有外部 GitHub 写操作均隔离在 Spring Boot 控制面；审批请求强制绑定内容 SHA-256 哈希并由授权角色放行后幂等执行。"
      />

      {errorMsg && <div className="mb-4 rounded-md border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-700">{errorMsg}</div>}

      <section className="grid gap-3 border-y border-line bg-white px-4 py-4 sm:grid-cols-3">
        <Summary icon={FileText} label="全部草稿" value={drafts.length} />
        <Summary icon={Clock3} label="待审批" value={pendingCount} tone="amber" />
        <Summary icon={CheckCircle2} label="已执行" value={executedCount} tone="green" />
      </section>

      <div className="mt-4 grid gap-5 xl:grid-cols-[360px_minmax(0,1fr)]">
        <section className="self-start rounded-md border border-line bg-white p-5">
          <div className="flex items-center gap-2 text-sm font-semibold text-ink">
            <ShieldAlert className="h-4 w-4 text-amber-600" />
            创建待审草稿
          </div>
          <p className="mt-2 text-xs leading-5 text-slate-500">草稿落库时自动冻结内容哈希，不会直接写入 GitHub。</p>
          <label className="mt-4 block text-sm font-medium text-slate-700">
            仓库
            <select
              className="mt-2 w-full rounded-md border border-line bg-white px-3 py-2 outline-none focus:border-teal-500"
              value={repoId}
              onChange={(event) => {
                setRepoId(event.target.value);
                void load(event.target.value);
              }}
            >
              {repos.map((repo) => (
                <option key={repo.id} value={repo.id}>
                  {repo.fullName}
                </option>
              ))}
            </select>
          </label>
          <label className="mt-4 block text-sm font-medium text-slate-700">
            PR / Issue 编号
            <input
              className="mt-2 w-full rounded-md border border-line px-3 py-2 outline-none focus:border-teal-500"
              value={targetNumber}
              onChange={(event) => setTargetNumber(event.target.value)}
            />
          </label>
          <label className="mt-4 block text-sm font-medium text-slate-700">
            标题
            <input
              className="mt-2 w-full rounded-md border border-line px-3 py-2 outline-none focus:border-teal-500"
              value={title}
              onChange={(event) => setTitle(event.target.value)}
            />
          </label>
          <label className="mt-4 block text-sm font-medium text-slate-700">
            待审查内容
            <textarea
              className="mt-2 min-h-40 w-full resize-none rounded-md border border-line px-3 py-2 text-sm leading-6 outline-none focus:border-teal-500"
              value={content}
              onChange={(event) => setContent(event.target.value)}
              placeholder="输入准备回写到 PR/Issue 的评论内容"
            />
          </label>
          <PrimaryButton className="mt-4 w-full gap-2" disabled={!repoId || !content.trim() || loading} onClick={createDraft}>
            <FileText className="h-4 w-4" />
            保存为待审批草稿
          </PrimaryButton>
        </section>

        <div className="space-y-4">
          {drafts.map((draft) => {
            const meta = statusMeta[draft.status] || { label: draft.status, className: "bg-panel text-slate-600 border-line" };
            return (
              <article key={draft.id} className="rounded-md border border-line bg-white p-5">
                <div className="flex flex-wrap items-start justify-between gap-3">
                  <div className="min-w-0">
                    <div className="flex flex-wrap items-center gap-2">
                      <h2 className="font-semibold text-ink">{draft.title || draft.draftType}</h2>
                      <span className={`rounded-full border px-2.5 py-1 text-xs font-medium ${meta.className}`}>{meta.label}</span>
                      <span className={`rounded-full px-2.5 py-1 text-xs ${draft.riskLevel === "high" ? "bg-rose-50 text-rose-700" : "bg-slate-100 text-slate-600"}`}>
                        {draft.riskLevel === "high" ? "高风险" : "中低风险"}
                      </span>
                    </div>
                    <div className="mt-2 text-xs text-slate-500">
                      {draft.draftType} · {draft.targetType} #{draft.targetNumber ?? "-"} · SHA256: {draft.contentHash?.slice(0, 12)} · {new Date(draft.createdAt).toLocaleString("zh-CN")}
                    </div>
                  </div>
                  {draft.status === "PENDING_CONFIRMATION" && (
                    <div className="flex gap-2">
                      <button
                        className="inline-flex items-center gap-1 rounded-md bg-teal-600 px-3 py-2 text-sm font-medium text-white transition hover:bg-teal-700 disabled:opacity-60"
                        disabled={loading}
                        onClick={() => approveDraft(draft)}
                      >
                        <Check className="h-4 w-4" />
                        审批并执行
                      </button>
                      <button
                        className="inline-flex items-center gap-1 rounded-md border border-line px-3 py-2 text-sm text-slate-600 transition hover:bg-panel disabled:opacity-60"
                        disabled={loading}
                        onClick={() => decideDraft(draft.id, "reject")}
                      >
                        <X className="h-4 w-4" />
                        驳回
                      </button>
                      <button
                        className="inline-flex items-center gap-1 rounded-md border border-line px-3 py-2 text-sm text-slate-600 transition hover:bg-panel disabled:opacity-60"
                        disabled={loading}
                        onClick={() => decideDraft(draft.id, "cancel")}
                      >
                        取消
                      </button>
                    </div>
                  )}
                </div>
                <div className="mt-4 whitespace-pre-wrap rounded-md border-l-4 border-teal-500 bg-panel px-4 py-3 text-sm leading-7 text-slate-700">
                  {draft.content}
                </div>
                {draft.status === "APPROVED_AND_EXECUTED" && (
                  <div className="mt-3 flex items-center gap-2 text-sm text-emerald-700">
                    <CheckCircle2 className="h-4 w-4" />
                    已通过控制面哈希核验并幂等执行，回执写入审计日志。
                  </div>
                )}
                {draft.status === "EXECUTION_FAILED" && draft.executionResultJson && (
                  <div className="mt-3 rounded-md bg-rose-50 p-3 text-sm text-rose-700">{draft.executionResultJson}</div>
                )}
              </article>
            );
          })}
          {drafts.length === 0 && <div className="rounded-md border border-dashed border-line bg-white p-5 text-sm text-slate-500">暂无安全草稿。</div>}

          <section className="rounded-md border border-line bg-white p-5">
            <div className="flex items-center gap-2 font-semibold text-ink">
              <Send className="h-4 w-4 text-teal-700" />
              控制面审计时间线
            </div>
            <div className="mt-4 space-y-0">
              {audits.slice(0, 10).map((item, index) => (
                <div key={item.id} className="relative flex gap-3 pb-4">
                  {index < Math.min(audits.length, 10) - 1 && <span className="absolute left-[7px] top-4 h-full w-px bg-line" />}
                  <span className={`relative mt-1 h-4 w-4 shrink-0 rounded-full border-4 border-white ${item.status === "success" ? "bg-emerald-500" : "bg-rose-500"}`} />
                  <div>
                    <div className="text-sm font-medium text-ink">{auditLabel(item.action)}</div>
                    <div className="mt-1 text-xs text-slate-500">
                      {item.status} · {new Date(item.createdAt).toLocaleString("zh-CN")}
                    </div>
                  </div>
                </div>
              ))}
              {audits.length === 0 && <div className="text-sm text-slate-500">暂无审计记录。</div>}
            </div>
          </section>
        </div>
      </div>
    </>
  );
}

function Summary({ icon: Icon, label, value, tone = "teal" }: { icon: typeof FileText; label: string; value: number; tone?: "teal" | "amber" | "green" }) {
  const color = tone === "amber" ? "text-amber-600" : tone === "green" ? "text-emerald-600" : "text-teal-700";
  return (
    <div className="flex items-center gap-3">
      <Icon className={`h-5 w-5 ${color}`} />
      <div>
        <div className="text-xs text-slate-500">{label}</div>
        <div className="mt-1 text-xl font-semibold text-ink">{value}</div>
      </div>
    </div>
  );
}

function auditLabel(action: string) {
  if (action === "action_draft.approve_execute") return "控制面审批并执行草稿";
  if (action === "action_draft.create") return "创建待审批草稿";
  if (action === "action_draft.reject") return "驳回草稿";
  if (action === "action_draft.cancel") return "取消草稿";
  return action;
}
