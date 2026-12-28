import type { Client } from 'openapi-fetch'
import { api } from './client'
import type { MyVehicle, VehicleCodes, VehicleInput } from './types'

type Json<T> = { content: { 'application/json': T } }
type ById = { parameters: { path: { vehicle_id: string } } }

/**
 * 아직 서버에 없어 모의 서버로만 도는 API(이슈 #32, 내 차량).
 * 서버에 생기면 npm run api:types로 형식을 다시 만들고 이 파일을 지운다.
 */
interface PendingPaths {
  '/api/vehicle-codes/': { get: { responses: { 200: Json<VehicleCodes> } } }
  '/api/driver/vehicles/': {
    get: { responses: { 200: Json<MyVehicle[]> } }
    post: { requestBody: Json<VehicleInput>; responses: { 201: Json<MyVehicle> } }
  }
  '/api/driver/vehicles/{vehicle_id}/': {
    patch: ById & { requestBody: Json<VehicleInput>; responses: { 200: Json<MyVehicle> } }
  }
}

export const pendingApi = api as unknown as Client<PendingPaths>
