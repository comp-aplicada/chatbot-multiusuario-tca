export const queryKeys = {
  me: ['me'] as const,
  dashboard: ['dashboard'] as const,
  documents: ['documents'] as const,
  documentList: (q: string, page: number) => ['documents', 'list', q, page] as const,
  document: (id: string) => ['documents', 'detail', id] as const,
  summaries: ['summaries'] as const,
  summaryList: (documentId: string | null, page: number) => ['summaries', 'list', documentId, page] as const,
  summary: (id: string) => ['summaries', 'detail', id] as const,
}
