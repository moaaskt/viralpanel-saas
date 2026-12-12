import { create } from 'zustand'
import {
  fetchMe as apiFetchMe,
  login as apiLogin,
  logout as apiLogout,
  type AuthUser,
} from '@/services/api'

/**
 * Sessão do usuário (S2): o token vive num cookie HttpOnly gravado pelo
 * back-end no login — o front guarda só o usuário, nunca o token.
 * O cookie antigo do template (`thisisjustarandomstring`) não existe mais.
 */
interface AuthState {
  auth: {
    user: AuthUser | null
    setUser: (user: AuthUser | null) => void
    login: (email: string, password: string) => Promise<AuthUser>
    logout: () => Promise<void>
    fetchMe: () => Promise<AuthUser | null>
    reset: () => void
  }
}

export const useAuthStore = create<AuthState>()((set, get) => ({
  auth: {
    user: null,
    setUser: (user) =>
      set((state) => ({ ...state, auth: { ...state.auth, user } })),
    login: async (email, password) => {
      const user = await apiLogin(email, password)
      get().auth.setUser(user)
      return user
    },
    logout: async () => {
      try {
        await apiLogout()
      } catch {
        // Sessão já inválida no servidor; limpa o estado local mesmo assim.
      }
      get().auth.setUser(null)
    },
    fetchMe: async () => {
      try {
        const user = await apiFetchMe()
        get().auth.setUser(user)
        return user
      } catch {
        get().auth.setUser(null)
        return null
      }
    },
    reset: () => {
      void get().auth.logout()
    },
  },
}))
