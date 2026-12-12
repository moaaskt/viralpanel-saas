import { createFileRoute } from '@tanstack/react-router'
import { NichesPage } from '@/features/niches'

export const Route = createFileRoute('/_authenticated/niches/')({
  component: NichesPage,
})
