import { beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('@/services/api', () => ({
  login: vi.fn(),
  logout: vi.fn(),
  fetchMe: vi.fn(),
}))

async function importAuthStore() {
  const { useAuthStore } = await import('./auth-store')
  return useAuthStore
}

async function importApiMock() {
  const api = await import('@/services/api')
  return api as unknown as {
    login: ReturnType<typeof vi.fn>
    logout: ReturnType<typeof vi.fn>
    fetchMe: ReturnType<typeof vi.fn>
  }
}

const sampleUser = {
  id: 'user-1',
  email: 'user@example.com',
  role: 'owner',
  tenant_id: 'tenant-default',
}

describe('useAuthStore', () => {
  beforeEach(() => {
    vi.resetModules()
    vi.clearAllMocks()
  })

  it('starts signed out (no token is kept in JS — it lives in an HttpOnly cookie)', async () => {
    const useAuthStore = await importAuthStore()

    expect(useAuthStore.getState().auth.user).toBeNull()
    expect('accessToken' in useAuthStore.getState().auth).toBe(false)
  })

  it('updates the signed-in user via setUser', async () => {
    const useAuthStore = await importAuthStore()

    useAuthStore.getState().auth.setUser({ ...sampleUser })

    expect(useAuthStore.getState().auth.user).toEqual(sampleUser)
  })

  it('login calls the API and stores the returned user', async () => {
    const useAuthStore = await importAuthStore()
    const api = await importApiMock()
    api.login.mockResolvedValue({ ...sampleUser })

    const user = await useAuthStore
      .getState()
      .auth.login('user@example.com', 'senha')

    expect(api.login).toHaveBeenCalledWith('user@example.com', 'senha')
    expect(user).toEqual(sampleUser)
    expect(useAuthStore.getState().auth.user).toEqual(sampleUser)
  })

  it('fetchMe stores the user on success and clears it on 401', async () => {
    const useAuthStore = await importAuthStore()
    const api = await importApiMock()
    api.fetchMe.mockResolvedValueOnce({ ...sampleUser })

    await expect(
      useAuthStore.getState().auth.fetchMe()
    ).resolves.toEqual(sampleUser)
    expect(useAuthStore.getState().auth.user).toEqual(sampleUser)

    api.fetchMe.mockRejectedValueOnce(new Error('401'))
    await expect(useAuthStore.getState().auth.fetchMe()).resolves.toBeNull()
    expect(useAuthStore.getState().auth.user).toBeNull()
  })

  it('logout calls the API and clears the user even when the API fails', async () => {
    const useAuthStore = await importAuthStore()
    const api = await importApiMock()
    useAuthStore.getState().auth.setUser({ ...sampleUser })

    api.logout.mockResolvedValueOnce(undefined)
    await useAuthStore.getState().auth.logout()
    expect(api.logout).toHaveBeenCalled()
    expect(useAuthStore.getState().auth.user).toBeNull()

    useAuthStore.getState().auth.setUser({ ...sampleUser })
    api.logout.mockRejectedValueOnce(new Error('network'))
    await useAuthStore.getState().auth.logout()
    expect(useAuthStore.getState().auth.user).toBeNull()
  })

  it('reset clears the user', async () => {
    const useAuthStore = await importAuthStore()
    useAuthStore.getState().auth.setUser({ ...sampleUser })

    // reset() dispara o logout em segundo plano; espera o estado limpar.
    useAuthStore.getState().auth.reset()

    await vi.waitFor(() =>
      expect(useAuthStore.getState().auth.user).toBeNull()
    )
  })
})
