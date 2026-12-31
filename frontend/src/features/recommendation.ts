import { api } from '@/shared/api/client'
import { call } from '@/shared/api/error'
import type { components } from '@/shared/api/schema'
import type { RequestCreate, ShipperRequest } from '@/shared/api/types'

export const fetchSlots = (id: string) =>
  call<components['schemas']['Slots']>(api.GET('/api/requests/{request_id}/slots/', {params:{path:{request_id:id}}}))

export const previewSlots = (body: Omit<RequestCreate,'submission_id'>) =>
  call<components['schemas']['UnregisteredSlots']>(api.POST('/api/requests/slots/preview/', {body}))

export const previewFare = (body: components['schemas']['FarePreviewInput']) =>
  call<components['schemas']['FarePreview']>(api.POST('/api/requests/fare/preview/', { body }))

export const compareFares = (body: components['schemas']['FareCompareInput']) =>
  call<components['schemas']['FareCompare']>(api.POST('/api/requests/fare/compare/', { body }))

export const findMatching = (id: string, body: components['schemas']['Matching']) =>
  call<ShipperRequest>(api.POST('/api/requests/{request_id}/matchings/', {params:{path:{request_id:id}},body}))

export const fetchOffers = () =>
  call<components['schemas']['OfferCard'][]>(api.GET('/api/offers/'))

export const respondOffer = (id: string, response: 'ACCEPTED'|'REJECTED') =>
  call(api.POST('/api/offers/{offer_id}/respond/', {params:{path:{offer_id:id}},body:{response}}))
