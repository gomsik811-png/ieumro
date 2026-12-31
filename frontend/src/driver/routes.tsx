import { Navigate, Route, Routes } from 'react-router'
import { CallDetailPage } from './CallDetailPage'
import { CallListPage } from './CallListPage'
import { ContractPage } from './ContractPage'
import { CostFormPage } from './CostFormPage'
import { DriverLayout } from './DriverLayout'
import { MyInfoPage } from './MyInfoPage'
import { RegionFormPage } from './RegionFormPage'
import { ScheduleFormPage } from './ScheduleFormPage'
import { SettlementListPage } from './SettlementListPage'
import { SettlementPage } from './SettlementPage'
import { ProfileFormPage } from './ProfileFormPage'
import { TripPage } from './TripPage'
import { ReceiptPage } from './ReceiptPage'
import { VehicleFormPage } from './VehicleFormPage'
import { OfferPage } from './OfferPage'

export default function DriverRoutes() {
  return (
    <Routes>
      <Route element={<DriverLayout />}>
        <Route path="offers" element={<OfferPage />} />
        <Route path="calls" element={<CallListPage />} />
        <Route path="calls/:requestId" element={<CallDetailPage />} />
        <Route path="trip" element={<TripPage />} />
        <Route path="settlement" element={<SettlementListPage />} />
        <Route path="settlement/:assignmentId" element={<SettlementPage />} />
        <Route path="settlement/:assignmentId/cost" element={<CostFormPage />} />
        <Route path="me" element={<MyInfoPage />} />
        <Route path="me/edit" element={<ProfileFormPage />} />
        <Route path="me/regions" element={<RegionFormPage />} />
        <Route path="me/schedule/new" element={<ScheduleFormPage />} />
        <Route path="me/schedule/:availabilityId" element={<ScheduleFormPage />} />
        <Route path="me/vehicles/new" element={<VehicleFormPage />} />
        <Route path="me/vehicles/:vehicleId" element={<VehicleFormPage />} />
        <Route path="assignments/:assignmentId/receipt" element={<ReceiptPage />} />
        <Route path="assignments/:assignmentId/contract" element={<ContractPage />} />
        <Route path="*" element={<Navigate to="/driver/calls" replace />} />
      </Route>
    </Routes>
  )
}
