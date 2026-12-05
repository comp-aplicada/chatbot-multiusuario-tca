import { z } from 'zod'

export const userSchema = z.object({
  id: z.string(),
  full_name: z.string(),
  username: z.string(),
  email: z.string(),
  bio: z.string().nullable(),
  avatar_url: z.string().nullable(),
  created_at: z.string(),
})

export const userEnvelopeSchema = z.object({ user: userSchema })

export const documentSchema = z.object({
  id: z.string(),
  name: z.string(),
  size_bytes: z.number(),
  page_count: z.number(),
  has_text: z.boolean(),
  created_at: z.string(),
  summary_count: z.number(),
})

export const summaryKindSchema = z.enum(['single', 'multi'])
export const summaryStatusSchema = z.enum(['pending', 'processing', 'done', 'failed'])
export const summaryStrategySchema = z.enum(['direct', 'map_reduce', 'consolidated'])

export const summarySchema = z.object({
  id: z.string(),
  kind: summaryKindSchema,
  status: summaryStatusSchema,
  documents: z.array(z.object({ id: z.string().nullable(), name: z.string() })),
  content: z.string().nullable().optional(),
  error: z.object({ code: z.string(), message: z.string() }).nullable(),
  strategy: summaryStrategySchema.nullable(),
  model: z.string(),
  llm_calls: z.number(),
  prompt_tokens: z.number(),
  completion_tokens: z.number(),
  created_at: z.string(),
  finished_at: z.string().nullable(),
  duration_ms: z.number().nullable(),
  is_child: z.boolean(),
})

export const documentEnvelopeSchema = z.object({ document: documentSchema })
export const documentDetailSchema = z.object({ document: documentSchema, summaries: z.array(summarySchema) })
export const documentPageSchema = z.object({ items: z.array(documentSchema), total: z.number() })
export const summaryEnvelopeSchema = z.object({ summary: summarySchema })
export const summaryPageSchema = z.object({ items: z.array(summarySchema), total: z.number() })

export const dashboardSchema = z.object({
  user: z.object({ full_name: z.string(), username: z.string(), avatar_url: z.string().nullable() }),
  stats: z.object({
    documents: z.number(),
    summaries_done: z.number(),
    storage_used_bytes: z.number(),
    storage_quota_bytes: z.number(),
  }),
  recent_documents: z.array(documentSchema),
  recent_summaries: z.array(summarySchema),
})

export const apiErrorBodySchema = z.object({
  error: z.object({
    code: z.string(),
    message: z.string(),
    fields: z.record(z.string(), z.string()).optional(),
  }),
})

export type User = z.infer<typeof userSchema>
export type DocumentItem = z.infer<typeof documentSchema>
export type Summary = z.infer<typeof summarySchema>
export type SummaryStatus = z.infer<typeof summaryStatusSchema>
export type SummaryStrategy = z.infer<typeof summaryStrategySchema>
export type DocumentDetail = z.infer<typeof documentDetailSchema>
export type DocumentPage = z.infer<typeof documentPageSchema>
export type SummaryPage = z.infer<typeof summaryPageSchema>
export type Dashboard = z.infer<typeof dashboardSchema>

export interface LoginInput {
  login: string
  password: string
}

export interface RegisterInput {
  full_name: string
  username: string
  email: string
  password: string
  bio?: string
  avatar?: File | null
}

export interface ProfileUpdateInput {
  full_name?: string
  email?: string
  bio?: string | null
  current_password?: string
}

export interface PasswordChangeInput {
  current_password: string
  new_password: string
}

export interface ListParams {
  limit?: number
  offset?: number
}
