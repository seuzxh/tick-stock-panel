import { lazy } from 'react'
import type { FrontendExtension } from '@/extensions/types'
import { IconPaper } from '@/components/BrandIcons'

export const DeliveryImport = lazy(() => import('./Page').then(m => ({ default: m.DeliveryImport })))

const extension: FrontendExtension = {
  id: 'official.delivery-import',
  apiVersion: 1,
  routes: [
    { id: 'delivery-import', path: '/delivery-import', component: DeliveryImport },
  ],
  navigation: [
    { id: 'delivery-import', routeId: 'delivery-import', label: '个人交易', icon: IconPaper },
  ],
}

export default extension
