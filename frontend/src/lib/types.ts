export type Role = "OWNER" | "ADMIN" | "MEMBER" | "VIEWER";
export type StepType = "research" | "analysis" | "report" | "review" | "approval" | "email";
export type Status =
  | "PENDING" | "QUEUED" | "RUNNING" | "WAITING_FOR_APPROVAL" | "PAUSED" | "COMPLETED" | "FAILED" | "CANCELLED";

export interface Page<T> {
  items: T[];
  total: number;
  limit: number;
  offset: number;
}

export interface Workspace {
  id: string;
  name: string;
  role: Role;
}

export interface WorkspaceDetail extends Workspace {
  monthly_token_limit: number;
  tokens_this_month: number;
  demo_mode: boolean;
  default_model: string;
}

export interface Step {
  id: string;
  type: StepType;
  name: string;
  instructions: string;
  depends_on: string[];
  when: "approved" | "rejected" | "always";
  tools: string[];
  max_retries: number;
  timeout_seconds: number;
  email_to: string | null;
  position: { x: number; y: number } | null;
}

export interface Definition {
  goal: string;
  nodes: Step[];
  limits: { max_tokens: number; timeout_seconds: number; max_revisions: number };
}

export interface Problem {
  node_id: string | null;
  message: string;
}

export interface WorkflowRow {
  id: string;
  name: string;
  description: string;
  version: number;
  updated_at: string;
}

export interface Workflow extends WorkflowRow {
  definition: Definition;
  problems: Problem[];
}

export interface ExecutionRow {
  id: string;
  workflow_id: string | null;
  workflow_name: string;
  workflow_version: number;
  status: Status;
  control: "pause" | "cancel" | null;
  error: string | null;
  review_outcome: "approved" | "rejected" | null;
  active_seconds: number;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
}

export interface Source {
  id: string;
  title: string;
  url: string | null;
}

export interface Task {
  node_id: string;
  revision: number;
  type: StepType;
  name: string;
  status: "RUNNING" | "WAITING" | "COMPLETED" | "FAILED" | "SKIPPED";
  attempts: number;
  error: string | null;
  text: string | null;
  outcome: "approved" | "rejected" | null;
  sources: Source[];
  started_at: string | null;
  finished_at: string | null;
}

export interface Approval {
  id: string;
  execution_id: string;
  workflow_name: string;
  node_id: string;
  title: string;
  payload: { kind: "email"; to: string; subject: string; body: string } | { kind: "content"; content: string };
  status: "PENDING" | "APPROVED" | "REJECTED" | "EXPIRED";
  comment: string | null;
  decided_by: string | null;
  decided_at: string | null;
  expires_at: string;
  created_at: string;
}

export interface LogEntry {
  id: number;
  time: string;
  level: string;
  event: string;
  node_id: string | null;
  message: string;
}

export interface Execution extends ExecutionRow {
  goal: string;
  definition: Definition;
  result: string | null;
  has_pdf: boolean;
  tasks: Task[];
  tool_calls: {
    id: string;
    node_id: string;
    tool: string;
    arguments: Record<string, string>;
    result: string | null;
    error: string | null;
    duration_ms: number;
  }[];
  // Decimal values arrive as strings, so exact cents survive JSON.
  usage: {
    node_id: string | null;
    input_tokens: number;
    output_tokens: number;
    cost_usd: string | null;
    calls: number;
    unpriced_calls: number;
  }[];
  approvals: Approval[];
  logs: LogEntry[];
}

export interface Agent {
  id: string;
  type: StepType;
  name: string;
  instructions: string;
  model: string | null;
  tools: string[];
  available_tools: string[];
}

export const FINISHED: Status[] = ["COMPLETED", "FAILED", "CANCELLED"];

export const TOOLS: Record<StepType, string[]> = {
  research: ["web_search", "read_url", "search_knowledge", "calculator"],
  analysis: ["calculator", "search_knowledge"],
  report: [],
  review: [],
  approval: [],
  email: [],
};

export const TOOL_NAMES: Record<string, string> = {
  web_search: "Search the web",
  read_url: "Read web pages",
  search_knowledge: "Search uploaded documents",
  calculator: "Calculator",
};

export const STEP_NAMES: Record<StepType, string> = {
  research: "Research",
  analysis: "Analysis",
  report: "Report",
  review: "Quality review",
  approval: "Approval",
  email: "Email",
};
