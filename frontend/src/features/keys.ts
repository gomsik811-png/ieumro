import type { QueryClient } from '@tanstack/react-query'

/** 조회 이름. 상세는 목록 이름으로 시작해 목록을 다시 조회하면 함께 바뀐다. */
export const keys = {
  me: ['me'],
  hubs: ['hubs'],
  hubPath: (from: string, to: string) => ['hubs', 'path', from, to],
  cargoCategories: ['cargo-categories'],
  vehicleCodes: ['vehicle-codes'],
  vehicles: ['vehicles'],
  regions: ['regions'],
  preferredRegions: ['preferred-regions'],
  requests: ['requests'],
  request: (id: string) => ['requests', id],
  calls: ['calls'],
  offers: ['offers'],
  availability: ['availability'],
  assignments: ['assignments'],
  assignment: (id: string) => ['assignments', id],
  locationConsent: ['location-consent'],
  location: (assignmentId: string) => ['location', assignmentId],
  contract: (assignmentId: string) => ['assignments', assignmentId, 'contract'],
  settlement: (assignmentId: string) => ['assignments', assignmentId, 'settlement'],
} as const

export const refetch = (
  client: QueryClient,
  ...names: ('me' | 'requests' | 'calls' | 'offers' | 'assignments' | 'availability' | 'vehicles')[]
) =>
  Promise.all(names.map((name) => client.invalidateQueries({ queryKey: keys[name] })))
