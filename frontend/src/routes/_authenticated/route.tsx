import { createFileRoute, redirect } from '@tanstack/react-router'
import { fetchMe } from '@/services/api'
import { useAuthStore } from '@/stores/auth-store'
import { AuthenticatedLayout } from '@/components/layout/authenticated-layout'

export const Route = createFileRoute('/_authenticated')({
  // S2: o grupo autenticado exige sessão real. Sem usuário no store, valida
  // o cookie HttpOnly no back-end; sem sessão, redireciona para o login
  // guardando a página atual para voltar depois do login.
  beforeLoad: async ({ location }) => {
    const { auth } = useAuthStore.getState()
    if (auth.user) return
    try {
      const user = await fetchMe()
      auth.setUser(user)
    } catch {
      throw redirect({
        to: '/sign-in',
        search: { redirect: location.href },
      })
    }
  },
  component: AuthenticatedLayout,
})
