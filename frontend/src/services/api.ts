import axios from 'axios';

const api = axios.create({
  baseURL: '/api',
  timeout: 10000,
  // S2: o token de sessão vive num cookie HttpOnly gravado pelo back-end;
  // o navegador precisa enviá-lo em cada chamada.
  withCredentials: true,
});

// ------------------------------------------------------------------
// Autenticação (S1/S2)
// ------------------------------------------------------------------

export interface AuthUser {
  id: string
  email: string
  role: string
  tenant_id: string
}

export const login = async (
  email: string,
  password: string
): Promise<AuthUser> => {
  const { data } = await api.post<AuthUser>('/auth/login', { email, password })
  return data
};

export const logout = async (): Promise<void> => {
  await api.post('/auth/logout')
};

export const fetchMe = async (): Promise<AuthUser> => {
  const { data } = await api.get<AuthUser>('/auth/me')
  return data
};

export interface HealthResponse {
  status: string;
  database: string;
  redis: string;
  timestamp: string;
}

export interface StatsResponse {
  total_runs: number;
  total_videos: number;
  total_scripts: number;
  total_publications: number;
  successful_runs: number;
  failed_runs: number;
  publications_by_platform: Record<string, number>;
}

export interface PipelineRun {
  id: string;
  started_at: string;
  stage: string;
  status: string;
  error_message?: string;
  duration_seconds?: number;
  run_metadata?: Record<string, any>;
}

export interface SourceVideo {
  id: string;
  platform: string;
  url: string;
  author?: string;
  metrics?: Record<string, any>;
  score?: number;
  collected_at: string;
  status: string;
}

export interface Script {
  id: string;
  source_video_id: string;
  transcription?: string;
  script_text?: string;
  hook?: string;
  version: number;
  created_at: string;
}

export interface Publication {
  id: string;
  asset_id: string;
  platform: string;
  scheduled_for?: string;
  published_at?: string;
  url?: string;
  status: string;
  title?: string;
  hook?: string;
  voice?: string;
  avatar?: string;
}

export interface Asset {
  id: string;
  script_id: string;
  asset_type: string;
  file_path: string;
  resolution?: string;
  duration_seconds?: number;
  created_at: string;
}

export interface TriggerResponse {
  task_id: string;
  message: string;
}

export const fetchHealth = async (): Promise<HealthResponse> => {
  const { data } = await api.get<HealthResponse>('/health');
  return data;
};

export const fetchStats = async (): Promise<StatsResponse> => {
  const { data } = await api.get<StatsResponse>('/stats');
  return data;
};

export const fetchRuns = async (limit: number = 30): Promise<PipelineRun[]> => {
  const { items } = await fetchRunsPage({ page_size: limit });
  return items;
};

export const fetchVideos = async (limit: number = 50): Promise<SourceVideo[]> => {
  const { items } = await fetchVideosPage({ page_size: limit });
  return items;
};

export const fetchScripts = async (videoId?: string): Promise<Script[]> => {
  const { items } = await fetchScriptsPage(
    videoId ? { source_video_id: videoId } : {}
  );
  return items;
};

export const fetchPublications = async (limit: number = 50): Promise<Publication[]> => {
  const { items } = await fetchPublicationsPage({ page_size: limit });
  return items;
};

export const fetchAssets = async (scriptId?: string): Promise<Asset[]> => {
  const { items } = await fetchAssetsPage(
    scriptId ? { script_id: scriptId } : {}
  );
  return items;
};

export const triggerPipeline = async (nicheId?: string): Promise<TriggerResponse> => {
  const body = nicheId ? { niche: nicheId } : {}
  const { data } = await api.post<TriggerResponse>('/runs/trigger', body)
  return data
};

// ------------------------------------------------------------------
// Nichos (personalização por perfil: tema, tom da voz, cor da legenda)
// ------------------------------------------------------------------

export interface NicheTheme {
  topicos: string[]
  hashtags: string[]
  buscas: string[]
}

export interface NicheAvatar {
  imagem?: string | null
  tamanho: number
  posicao: string
  borda_cor: string
  borda_largura: number
}

export interface NicheLegenda {
  fonte: string
  tamanho: number
  cor_texto: string
  cor_fundo: string
  posicao: string
}

export interface Niche {
  id: string
  display_name: string
  tema: NicheTheme
  tom_da_voz: string
  cor_da_legenda: string
  avatar: NicheAvatar
  legenda: NicheLegenda
}

export interface NicheInput {
  display_name: string
  tema: NicheTheme
  tom_da_voz: string
  cor_da_legenda: string
  avatar: NicheAvatar
  legenda: NicheLegenda
}

export const fetchNiches = async (): Promise<Niche[]> => {
  const { data } = await api.get<Niche[] | { nichos: Niche[] }>('/niches')
  if (Array.isArray(data)) return data
  return data.nichos ?? []
};

export const fetchNiche = async (id: string): Promise<Niche> => {
  const { data } = await api.get<Niche>(`/niches/${encodeURIComponent(id)}`)
  return data
};

export const createNiche = async (
  input: NicheInput & { id: string }
): Promise<Niche> => {
  const { data } = await api.post<Niche>('/niches', input)
  return data
};

export const updateNiche = async (
  id: string,
  input: NicheInput
): Promise<Niche> => {
  const { data } = await api.put<Niche>(`/niches/${encodeURIComponent(id)}`, input)
  return data
};

export const deleteNiche = async (id: string): Promise<void> => {
  await api.delete(`/niches/${encodeURIComponent(id)}`)
};

// ------------------------------------------------------------------
// Observabilidade (nova aba) + listas paginadas (seção 5 do plano)
// ------------------------------------------------------------------

export interface ComponentHealth {
  name: string;
  label: string;
  status: string;
  latency_ms?: number | null;
  detail: string;
}

export interface QueueSummary {
  queued: number;
  active: number;
  reserved: number;
  scheduled: number;
  workers: number;
}

export interface OverviewResponse {
  status: string;
  checked_at: string;
  components: ComponentHealth[];
  queue: QueueSummary;
  running_runs: number;
  failed_runs_24h: number;
  last_run?: PipelineRun | null;
}

export interface QueueTask {
  id: string;
  name: string;
  state: string;
  worker?: string | null;
  args_summary?: string | null;
  waiting_seconds?: number | null;
  eta?: string | null;
}

export interface QueueResponse {
  queued: number;
  active: number;
  reserved: number;
  scheduled: number;
  tasks: QueueTask[];
  checked_at: string;
}

export interface WorkerInfo {
  name: string;
  status: string;
  queues: string[];
  active_tasks: number;
}

export interface WorkersResponse {
  workers: WorkerInfo[];
  checked_at: string;
}

export interface FailureItem {
  kind: string;
  id: string;
  title: string;
  stage?: string | null;
  status: string;
  occurred_at: string;
  duration_seconds?: number | null;
  error_message?: string | null;
  platform?: string | null;
  retryable: boolean;
}

export interface PageResult<T> {
  items: T[];
  total: number;
}

export interface RetryRunResponse {
  run_id: string;
  task_id: string;
  retry_of: string;
  message: string;
}

export interface ListParams {
  page?: number;
  page_size?: number;
  sort_by?: string;
  sort_dir?: 'asc' | 'desc';
  status?: string;
  [key: string]: string | number | undefined;
}

const buildListQuery = (params: ListParams = {}) => {
  const search = new URLSearchParams();
  if (params.page !== undefined) search.set('page', String(params.page));
  if (params.page_size !== undefined) search.set('page_size', String(params.page_size));
  if (params.sort_by) search.set('sort_by', params.sort_by);
  if (params.sort_dir) search.set('sort_dir', params.sort_dir);
  if (params.status) search.set('status', params.status);
  for (const [key, value] of Object.entries(params)) {
    if (['page', 'page_size', 'sort_by', 'sort_dir', 'status'].includes(key)) continue;
    if (value !== undefined && value !== '') search.set(key, String(value));
  }
  const query = search.toString();
  return query ? `?${query}` : '';
};

const readPageResult = <T,>(data: T[], headers: { [key: string]: unknown }): PageResult<T> => ({
  items: data,
  total: Number(headers['x-total-count'] ?? data.length),
});

export const fetchOverview = async (): Promise<OverviewResponse> => {
  const { data } = await api.get<OverviewResponse>('/observability/overview');
  return data;
};

export const fetchQueueDetail = async (): Promise<QueueResponse> => {
  const { data } = await api.get<QueueResponse>('/observability/queue');
  return data;
};

export const fetchWorkers = async (): Promise<WorkersResponse> => {
  const { data } = await api.get<WorkersResponse>('/observability/workers');
  return data;
};

export const fetchFailures = async (params: ListParams = {}): Promise<PageResult<FailureItem>> => {
  const { data, headers } = await api.get<FailureItem[]>(
    `/observability/failures${buildListQuery(params)}`
  );
  return readPageResult(data, headers);
};

export const fetchRunsPage = async (params: ListParams = {}): Promise<PageResult<PipelineRun>> => {
  const { data, headers } = await api.get<PipelineRun[]>(`/runs${buildListQuery(params)}`);
  return readPageResult(data, headers);
};

export const fetchVideosPage = async (params: ListParams = {}): Promise<PageResult<SourceVideo>> => {
  const { data, headers } = await api.get<SourceVideo[]>(`/videos${buildListQuery(params)}`);
  return readPageResult(data, headers);
};

export const fetchScriptsPage = async (
  params: ListParams & { source_video_id?: string } = {}
): Promise<PageResult<Script>> => {
  const { data, headers } = await api.get<Script[]>(`/scripts${buildListQuery(params)}`);
  return readPageResult(data, headers);
};

export const fetchPublicationsPage = async (
  params: ListParams & { platform?: string; asset_id?: string } = {}
): Promise<PageResult<Publication>> => {
  const { data, headers } = await api.get<Publication[]>(
    `/publications${buildListQuery(params)}`
  );
  return readPageResult(data, headers);
};

export const fetchAssetsPage = async (
  params: ListParams & { script_id?: string; asset_type?: string } = {}
): Promise<PageResult<Asset>> => {
  const { data, headers } = await api.get<Asset[]>(`/assets${buildListQuery(params)}`);
  return readPageResult(data, headers);
};

export const retryRun = async (runId: string, origin = 'observability'): Promise<RetryRunResponse> => {
  const { data } = await api.post<RetryRunResponse>(
    `/runs/${runId}/retry?origin=${encodeURIComponent(origin)}`
  );
  return data;
};

export const retryPublication = async (
  publicationId: string,
  origin = 'observability'
): Promise<Publication> => {
  const { data } = await api.post<Publication>(
    `/publications/${publicationId}/retry?origin=${encodeURIComponent(origin)}`
  );
  return data;
};

export default api;

