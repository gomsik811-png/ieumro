import { Navigate, Route, Routes } from 'react-router'
import { CallDetailPage } from './CallDetailPage'
import { CallListPage } from './CallListPage'
import { ContractPage } from './ContractPage'
import { DriverLayout } from './DriverLayout'
import { TripPage } from './TripPage'
import { OfferPage } from './OfferPage'

export default function DriverRoutes() {
  return (
    <Routes>
      <Route element={<DriverLayout />}>
        <Route path="offers" element={<OfferPage />} />
        <Route path="calls" element={<CallListPage />} />
        <Route path="calls/:requestId" element={<CallDetailPage />} />
        <Route path="trip" element={<TripPage />} />
        <Route path="assignments/:assignmentId/contract" element={<ContractPage />} />
        <Route path="*" element={<Navigate to="/driver/calls" replace />} />
      </Route>
    </Routes>
  )
}
