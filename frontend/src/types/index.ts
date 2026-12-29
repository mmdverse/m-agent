export type NavKey = 'chat' | 'operations' | 'infrastructure' | 'studio' | 'diagnostics' | 'projects' | 'agents' | 'providers' | 'browser' | 'mcp' | 'skills' | 'files' | 'memory' | 'settings' | 'logs'
export type ThemeMode = 'dark' | 'light' | 'system'
export type Lang = 'fa' | 'en'

export interface Event {
  id: string; type: string; timestamp: string; run_id?: string; agent?: string;
  tool?: string; status: string; message: string; data?: Record<string, unknown>
}
export type SegmentKind = 'think'|'plan'|'tool_call'|'tool_result'|'recovery'|'verify'|'artifact'|'answer'|'note'|'repair'
export type SegmentStatus = 'running'|'ok'|'error'|'skipped'|'info'
/** One step of a turn's progressive trace (think → tool → recovery → verify → answer). */
export interface Segment {
  segment_id: string; conversation_id?: string; run_id: string; step_id?: string; seq: number
  kind: SegmentKind; status: SegmentStatus; title: string; body?: string; tool?: string
  duration_ms?: number; tokens?: number; payload?: Record<string, any>; created_at?: string
  /** present only in the compact digest embedded in message metadata */
  count?: never
}
export interface MessageSegment { seq: number; kind: SegmentKind; status: SegmentStatus; title: string; tool?: string; duration_ms?: number }
export interface Message {
  id: string; role: 'user'|'assistant'|'system'|'tool'; content: string;
  run_id?: string; model_id?: string; metadata?: Record<string, any>; created_at: string
}
export interface Conversation {
  id: string; title: string; project_id?: string; model_id?: string; auto_model: boolean;
  message_count: number; created_at: string; updated_at: string; messages?: Message[]
}
export interface ModelConfig {
  id: string; provider_id: string; model_id: string; display_name: string; enabled: boolean;
  is_default: boolean; capabilities: Record<string, any>; status: string; latency_ms?: number;
  priority: number; last_error?: string
}
export interface Provider {
  id: string; name: string; base_url: string; api_key_masked: string; has_api_key: boolean;
  advanced: Record<string, any>; status: string; last_error: string; enabled: boolean;
  model_count: number; models: ModelConfig[]; default_model?: ModelConfig; created_at: string
}
export interface Agent {
  id: string; name: string; description: string; responsibilities: string[];
  system_prompt: string; preferred_model?: string; fallback_model?: string;
  available_tools: string[]; execution_policy: Record<string, any>; timeout: number;
  resource_budget: Record<string, any>; enabled: boolean; is_system: boolean
}
export interface TaskStep {
  id: string; order_index: number; title: string; description: string; agent_id: string;
  tool_name?: string; depends_on: string[]; status: string; result: string; error: string;
  duration_ms: number; started_at?: string
}
export interface Task {
  id: string; conversation_id?: string; request: string; status: string; plan: any;
  result: string; selected_model?: string; selection_reason: string; fallback_reason: string;
  error: string; artifacts: string[]; created_at: string; steps: TaskStep[]
}
export interface FileItem {
  name: string; path: string; kind: 'file'|'directory'; size: number;
  mime_type: string; extension: string; modified: string; previewable?: boolean
}
export interface MemoryItem {
  id: string; category: string; content: string; project_id?: string; tags: string[];
  importance: number; conflict?: boolean; relevance?: number; created_at: string; updated_at: string
}
export interface SkillItem {
  id: string; name: string; description: string; enabled: boolean; validated: boolean;
  status: string; metadata: Record<string, any>; files: string[]
}
export interface MCPToolItem {
  id: string; name: string; description: string; input_schema: any; enabled: boolean; permission: string
}
export interface MCPServer {
  id: string; name: string; transport: 'stdio'|'streamable_http'; command: string; args: string[];
  url: string; status: string; last_error: string; enabled: boolean; tools: MCPToolItem[]
}
export interface ToolSpec {
  id: string; name: string; description: string; input_schema: any; permission: string;
  timeout: number; category: string; availability: string; enabled: boolean
}
export interface Project {
  id: string; name: string; description: string; root_path: string; file_count: number;
  memory_count: number; conversation_count: number; task_count: number; created_at: string
}
