import { Navigate, Route, Routes } from 'react-router'
import { RequestNewPage } from './RequestNewPage'
import { RequestPage } from './RequestPage'
import { ShipperHome, ShipperLayout } from './ShipperLayout'

export default function ShipperRoutes() {
  return (
    <Routes>
      <Route element={<ShipperLayout />}>
        <Route index element={<ShipperHome />} />
        <Route path="requests/new" element={<RequestNewPage />} />
        <Route path="requests/:requestId" element={<RequestPage />} />
        <Route path="*" element={<Navigate to="/shipper" replace />} />
      </Route>
    </Routes>
  )
}
