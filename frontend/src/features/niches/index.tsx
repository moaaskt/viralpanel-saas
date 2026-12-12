import { useCallback, useEffect, useState } from 'react'
import {
  AlertCircle,
  CheckCircle2,
  Hash,
  Layers,
  Loader2,
  Mic,
  Pencil,
  Play,
  Plus,
  RefreshCw,
  Search,
  Sparkles,
  Star,
  Trash2,
} from 'lucide-react'
import { toast } from 'sonner'
import { ConfirmDialog } from '@/components/confirm-dialog'
import { ViralHeader } from '@/components/layout/viral-header'
import { Main } from '@/components/layout/main'
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from '@/components/ui/card'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { Skeleton } from '@/components/ui/skeleton'
import {
  fetchHealth,
  fetchNiches,
  deleteNiche,
  triggerPipeline,
  type HealthResponse,
  type Niche,
} from '@/services/api'
import { NicheFormDialog } from './niche-form-dialog'

const ZUNTO_NICHE_ID = 'curiosidades'

function isZunto(niche: Niche) {
  return niche.id === ZUNTO_NICHE_ID
}

export function NichesPage() {
  const [health, setHealth] = useState<HealthResponse | null>(null)
  const [niches, setNiches] = useState<Niche[]>([])
  const [loading, setLoading] = useState(true)
  const [loadError, setLoadError] = useState<string | null>(null)
  const [selectedId, setSelectedId] = useState<string | null>(null)
  const [confirmOpen, setConfirmOpen] = useState(false)
  const [triggering, setTriggering] = useState(false)
  const [formOpen, setFormOpen] = useState(false)
  const [formNiche, setFormNiche] = useState<Niche | null>(null)
  const [formNonce, setFormNonce] = useState(0)
  const [deleteTarget, setDeleteTarget] = useState<Niche | null>(null)
  const [deleting, setDeleting] = useState(false)

  const selected = niches.find((n) => n.id === selectedId) ?? null

  const loadData = useCallback(async () => {
    setLoading(true)
    setLoadError(null)
    try {
      const [hData, nData] = await Promise.all([
        fetchHealth().catch(() => null),
        fetchNiches(),
      ])
      setHealth(hData)
      setNiches(nData)
      // Padrão: Zunto (curiosidades) já vem selecionado
      if (nData.some((n) => n.id === ZUNTO_NICHE_ID)) {
        setSelectedId(ZUNTO_NICHE_ID)
      } else if (nData.length > 0) {
        setSelectedId(nData[0].id)
      }
    } catch (err: unknown) {
      setLoadError(
        err instanceof Error ? err.message : 'Não foi possível carregar os nichos.',
      )
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    void loadData()
  }, [loadData])

  const handleConfirmTrigger = async () => {
    if (!selected) return
    setTriggering(true)
    try {
      const res = await triggerPipeline(selected.id)
      toast.success(`Esteira do nicho ${selected.display_name} disparada!`, {
        description: `Task ID: ${res.task_id}`,
      })
      setConfirmOpen(false)
    } catch (err: unknown) {
      toast.error(`Falha ao disparar a esteira do nicho ${selected.display_name}`, {
        description: err instanceof Error ? err.message : undefined,
      })
    } finally {
      setTriggering(false)
    }
  }

  const handleConfirmDelete = async () => {
    if (!deleteTarget) return
    setDeleting(true)
    try {
      await deleteNiche(deleteTarget.id)
      toast.success(`Nicho ${deleteTarget.display_name} excluído.`)
      setDeleteTarget(null)
      void loadData()
    } catch (err: unknown) {
      toast.error(`Falha ao excluir o nicho ${deleteTarget.display_name}`, {
        description: err instanceof Error ? err.message : undefined,
      })
    } finally {
      setDeleting(false)
    }
  }

  const openCreateForm = () => {
    setFormNiche(null)
    setFormNonce((n) => n + 1)
    setFormOpen(true)
  }

  const openEditForm = (niche: Niche) => {
    setFormNiche(niche)
    setFormNonce((n) => n + 1)
    setFormOpen(true)
  }

  return (
    <>
      <ViralHeader
        title='Nichos'
        subtitle='Escolha um nicho para disparar a esteira com tema, tom de voz e cor de legenda próprios'
        health={health}
        isLoading={loading}
        onRefresh={() => void loadData()}
      />

      <Main className='flex flex-col gap-6 p-4 sm:p-6 lg:p-8 max-w-[1600px] mx-auto w-full'>
        <div className='flex items-center justify-end'>
          <Button
            onClick={openCreateForm}
            size='sm'
            className='gap-1.5 text-xs h-8 font-medium'
          >
            <Plus className='size-3.5' />
            Novo nicho
          </Button>
        </div>
        {loading ? (
          <div className='grid gap-4 sm:grid-cols-2 lg:grid-cols-3' aria-busy='true'>
            {Array.from({ length: 6 }).map((_, i) => (
              <Card key={i} className='rounded-xl border border-border/80 bg-card shadow-xs'>
                <CardHeader className='p-5 pb-3'>
                  <Skeleton className='h-5 w-32' />
                  <Skeleton className='h-3 w-48 mt-1' />
                </CardHeader>
                <CardContent className='p-5 pt-0 space-y-3'>
                  <Skeleton className='h-4 w-full' />
                  <Skeleton className='h-4 w-3/4' />
                  <Skeleton className='h-4 w-1/2' />
                </CardContent>
              </Card>
            ))}
          </div>
        ) : loadError ? (
          <Card className='rounded-xl border border-border/80 bg-card shadow-xs'>
            <CardContent className='flex flex-col items-center justify-center py-12 text-center px-4'>
              <AlertCircle className='size-10 text-rose-600 dark:text-rose-400 opacity-70 mb-2' />
              <p className='text-sm font-semibold text-foreground'>
                Não foi possível carregar os nichos.
              </p>
              <p className='text-xs text-muted-foreground mt-0.5 max-w-md'>
                Verifique se o back-end está no ar e se você está logado.{' '}
                {loadError}
              </p>
              <Button
                variant='outline'
                size='sm'
                onClick={() => void loadData()}
                className='mt-4 gap-1.5 text-xs h-8 font-medium'
              >
                <RefreshCw className='size-3.5' />
                Tentar novamente
              </Button>
            </CardContent>
          </Card>
        ) : niches.length === 0 ? (
          <Card className='rounded-xl border border-border/80 bg-card shadow-xs'>
            <CardContent className='flex flex-col items-center justify-center py-12 text-center px-4'>
              <Layers className='size-10 opacity-30 mb-2 text-muted-foreground' />
              <p className='text-sm font-semibold text-foreground'>
                Nenhum nicho cadastrado.
              </p>
              <p className='text-xs text-muted-foreground mt-0.5'>
                Crie um nicho pelo botão “Novo nicho” acima — ele já pode
                disparar a esteira sem editar arquivo nem reiniciar a API.
              </p>
            </CardContent>
          </Card>
        ) : (
          <>
            {/* Grade de nichos */}
            <div
              className='grid gap-4 sm:grid-cols-2 lg:grid-cols-3'
              role='group'
              aria-label='Nichos disponíveis'
            >
              {niches.map((niche) => {
                const isSelected = niche.id === selectedId
                const zunto = isZunto(niche)
                return (
                  <button
                    key={niche.id}
                    type='button'
                    onClick={() => setSelectedId(niche.id)}
                    aria-pressed={isSelected}
                    aria-label={`Selecionar nicho ${niche.display_name}`}
                    className={`text-left rounded-xl border bg-card shadow-xs transition-all focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary hover:shadow-sm ${
                      isSelected
                        ? 'border-primary ring-2 ring-primary/40'
                        : 'border-border/80 hover:border-border'
                    }`}
                  >
                    <div className='p-5 pb-3'>
                      <div className='flex items-start justify-between gap-2'>
                        <h3 className='text-base font-bold text-foreground'>
                          {niche.display_name}
                        </h3>
                        <div className='flex items-center gap-1 shrink-0'>
                          <button
                            type='button'
                            aria-label={`Editar nicho ${niche.display_name}`}
                            onClick={(e) => {
                              e.stopPropagation()
                              openEditForm(niche)
                            }}
                            className='p-1.5 rounded-md text-muted-foreground hover:text-foreground hover:bg-muted transition-colors'
                          >
                            <Pencil className='size-3.5' />
                          </button>
                          <button
                            type='button'
                            aria-label={`Excluir nicho ${niche.display_name}`}
                            onClick={(e) => {
                              e.stopPropagation()
                              setDeleteTarget(niche)
                            }}
                            className='p-1.5 rounded-md text-muted-foreground hover:text-rose-600 hover:bg-rose-50 dark:hover:bg-rose-950 transition-colors'
                          >
                            <Trash2 className='size-3.5' />
                          </button>
                          {zunto && (
                            <Badge className='gap-1 bg-amber-500 text-white hover:bg-amber-500 dark:bg-amber-600 dark:hover:bg-amber-600 shrink-0'>
                              <Star className='size-3' />
                              Padrão / Zunto
                            </Badge>
                          )}
                        </div>
                      </div>
                      {isSelected && (
                        <p className='text-[11px] font-semibold text-primary mt-0.5 flex items-center gap-1'>
                          <CheckCircle2 className='size-3' />
                          Nicho selecionado
                        </p>
                      )}
                    </div>
                    <div className='px-5 pb-5 space-y-3 text-xs'>
                      {/* Tópicos */}
                      <div>
                        <p className='text-[10px] uppercase font-bold tracking-wider text-muted-foreground mb-1.5'>
                          Tópicos
                        </p>
                        <div className='flex flex-wrap gap-1.5'>
                          {niche.tema.topicos.map((topico) => (
                            <Badge key={topico} variant='secondary' className='font-medium'>
                              {topico}
                            </Badge>
                          ))}
                        </div>
                      </div>
                      {/* Hashtags */}
                      <div>
                        <p className='text-[10px] uppercase font-bold tracking-wider text-muted-foreground mb-1.5'>
                          Hashtags
                        </p>
                        <div className='flex flex-wrap gap-1.5'>
                          {niche.tema.hashtags.map((tag) => (
                            <span
                              key={tag}
                              className='inline-flex items-center gap-0.5 text-sky-700 dark:text-sky-400 font-medium'
                            >
                              <Hash className='size-3' />
                              {tag.replace(/^#/, '')}
                            </span>
                          ))}
                        </div>
                      </div>
                      {/* Tom da voz */}
                      <div className='flex items-start gap-1.5'>
                        <Mic className='size-3.5 text-muted-foreground shrink-0 mt-0.5' />
                        <p className='text-muted-foreground italic leading-snug'>
                          “{niche.tom_da_voz}”
                        </p>
                      </div>
                      {/* Cor da legenda */}
                      <div className='flex items-center gap-2 pt-1 border-t border-border/60'>
                        <span
                          className='size-5 rounded-md border border-border shrink-0'
                          style={{ backgroundColor: niche.cor_da_legenda }}
                          aria-hidden='true'
                        />
                        <span className='text-muted-foreground'>Cor da legenda</span>
                        <code className='font-mono font-semibold text-foreground'>
                          {niche.cor_da_legenda}
                        </code>
                      </div>
                      {/* Avatar e legenda do nicho */}
                      <div className='flex items-center gap-2 pt-1 border-t border-border/60'>
                        <span
                          className='size-5 rounded-full shrink-0 border-2'
                          style={{ borderColor: niche.avatar.borda_cor }}
                          aria-hidden='true'
                        />
                        <span className='text-muted-foreground'>
                          Avatar {niche.avatar.tamanho}px · {niche.avatar.posicao}
                        </span>
                        <span className='text-muted-foreground ml-auto'>
                          {niche.legenda.fonte} {niche.legenda.tamanho}px
                        </span>
                      </div>
                    </div>
                  </button>
                )
              })}
            </div>

            {/* Prévia da personalização do nicho selecionado */}
            {selected && (
              <Card className='rounded-xl border border-border/80 bg-card shadow-xs overflow-hidden'>
                <CardHeader className='p-5 pb-3 border-b border-border/60 bg-muted/20'>
                  <div className='flex items-center justify-between gap-3 flex-wrap'>
                    <div>
                      <CardTitle className='text-sm font-bold uppercase tracking-wider text-foreground'>
                        Prévia — {selected.display_name}
                      </CardTitle>
                      <CardDescription className='text-xs mt-0.5'>
                        Assim a personalização deste nicho aparece no vídeo final
                      </CardDescription>
                    </div>
                    {isZunto(selected) && (
                      <Badge className='gap-1 bg-amber-500 text-white hover:bg-amber-500 dark:bg-amber-600 dark:hover:bg-amber-600'>
                        <Star className='size-3' />
                        Perfil nº 1 — Zunto
                      </Badge>
                    )}
                  </div>
                </CardHeader>
                <CardContent className='p-5'>
                  <div className='grid gap-6 lg:grid-cols-[240px_1fr]'>
                    {/* Quadro 9:16 — como a personalização aparece no vídeo */}
                    <div>
                      <p className='text-[10px] uppercase font-bold tracking-wider text-muted-foreground mb-2'>
                        Quadro do vídeo (9:16)
                      </p>
                      <div className='relative mx-auto w-full max-w-[220px] aspect-[9/16] rounded-lg bg-zinc-950 overflow-hidden border border-border/60'>
                        {/* Cena (ilustrativa) */}
                        <div className='absolute inset-0 bg-[radial-gradient(circle_at_50%_35%,rgba(255,255,255,0.10),transparent_65%)]' />
                        <p className='absolute top-3 left-0 right-0 text-center text-[10px] font-medium tracking-wide text-zinc-500'>
                          cena do vídeo
                        </p>
                        {/* Legenda — caixa preta, embaixo à esquerda */}
                        <div className='absolute left-2 bottom-14 right-16 rounded-[3px] bg-black/95 px-1.5 py-1'>
                          <p
                            className='text-[11px] font-bold leading-snug text-white'
                            style={{ fontFamily: selected.legenda.fonte }}
                          >
                            Você sabia que{' '}
                            <span style={{ color: selected.cor_da_legenda }}>
                              {selected.tema.topicos[0] ?? selected.display_name.toLowerCase()}
                            </span>{' '}
                            pode te surpreender?
                          </p>
                        </div>
                        {/* Avatar — círculo embaixo à direita, borda do nicho */}
                        <div
                          className='absolute right-2 bottom-3 flex items-center justify-center rounded-full bg-zinc-800 text-sm font-bold text-zinc-100'
                          style={{
                            width: 52,
                            height: 52,
                            border: `${Math.max(2, Math.round(selected.avatar.borda_largura / 2))}px solid ${selected.avatar.borda_cor}`,
                          }}
                          aria-label={`Avatar do nicho, ${selected.avatar.tamanho}px no vídeo, posição ${selected.avatar.posicao}`}
                        >
                          {selected.display_name.charAt(0)}
                        </div>
                      </div>
                      <p className='text-[11px] text-muted-foreground mt-2 text-center'>
                        Avatar {selected.avatar.tamanho}px · {selected.avatar.posicao} ·
                        borda {selected.avatar.borda_largura}px{' '}
                        <code className='font-mono font-semibold text-foreground'>
                          {selected.avatar.borda_cor}
                        </code>
                      </p>
                      <p className='text-[11px] text-muted-foreground mt-0.5 text-center'>
                        Legenda {selected.legenda.fonte} {selected.legenda.tamanho}px ·{' '}
                        {selected.legenda.posicao}
                      </p>
                    </div>

                    {/* Tema e tom */}
                    <div className='space-y-4 text-xs'>
                      <div>
                        <p className='text-[10px] uppercase font-bold tracking-wider text-muted-foreground mb-1.5 flex items-center gap-1'>
                          <Search className='size-3' />
                          Buscas da garimpagem
                        </p>
                        <ul className='space-y-1 text-muted-foreground'>
                          {selected.tema.buscas.map((busca) => (
                            <li key={busca} className='flex gap-1.5'>
                              <span aria-hidden='true'>•</span>
                              <span>{busca}</span>
                            </li>
                          ))}
                        </ul>
                      </div>
                      <div>
                        <p className='text-[10px] uppercase font-bold tracking-wider text-muted-foreground mb-1.5 flex items-center gap-1'>
                          <Mic className='size-3' />
                          Tom da voz
                        </p>
                        <p className='text-foreground font-medium leading-snug'>
                          {selected.tom_da_voz}
                        </p>
                      </div>
                      <div className='flex items-center gap-2'>
                        <span
                          className='size-6 rounded-md border border-border shrink-0'
                          style={{ backgroundColor: selected.cor_da_legenda }}
                          aria-hidden='true'
                        />
                        <span className='text-muted-foreground'>Cor da legenda</span>
                        <code className='font-mono font-semibold text-foreground'>
                          {selected.cor_da_legenda}
                        </code>
                      </div>
                      <p className='text-[11px] leading-relaxed text-muted-foreground rounded-lg border border-border/70 bg-muted/30 p-2.5'>
                        A prévia acima usa as medidas reais do nicho (avatar e
                        legenda nas posições do padrão v8). O vídeo final usa
                        a mesma personalização — confira o quadro antes de
                        disparar a esteira.
                      </p>
                    </div>
                  </div>

                  <div className='mt-6 pt-4 border-t border-border/60 flex flex-col sm:flex-row sm:items-center gap-3'>
                    <Button
                      onClick={() => setConfirmOpen(true)}
                      className='gap-2 bg-slate-900 hover:bg-slate-800 text-white dark:bg-slate-100 dark:text-slate-900 dark:hover:bg-white shadow-xs'
                    >
                      <Play className='size-4' />
                      Disparar esteira deste nicho
                    </Button>
                    <p className='text-[11px] text-muted-foreground'>
                      Dispara a esteira completa (garimpagem, roteiro, render e
                      publicação) usando o tema, o tom e a cor de{' '}
                      <strong className='text-foreground'>{selected.display_name}</strong>.
                    </p>
                  </div>
                </CardContent>
              </Card>
            )}
          </>
        )}
      </Main>

      {/* Dialog de confirmação do disparo */}
      <Dialog open={confirmOpen} onOpenChange={setConfirmOpen}>
        <DialogContent className='max-w-md border-border bg-card'>
          <DialogHeader className='border-b border-border/60 pb-3'>
            <div className='flex items-center gap-2.5'>
              <div className='p-1.5 rounded-md bg-slate-900 text-white dark:bg-slate-100 dark:text-slate-900'>
                <Sparkles className='size-4' />
              </div>
              <div>
                <DialogTitle className='text-base font-bold text-foreground'>
                  Disparar a esteira do nicho {selected?.display_name}?
                </DialogTitle>
                <DialogDescription className='text-xs mt-0.5'>
                  A esteira vai rodar de verdade: garimpagem, roteiro, render e
                  publicação com a personalização deste nicho.
                </DialogDescription>
              </div>
            </div>
          </DialogHeader>

          {selected && (
            <div className='space-y-3 py-2 text-xs'>
              <div className='grid grid-cols-2 gap-3'>
                <div className='rounded-lg border border-border/70 bg-muted/30 p-2.5'>
                  <p className='text-[10px] uppercase font-bold text-muted-foreground'>
                    Tópicos
                  </p>
                  <p className='mt-1 font-semibold text-foreground leading-snug'>
                    {selected.tema.topicos.join(', ')}
                  </p>
                </div>
                <div className='rounded-lg border border-border/70 bg-muted/30 p-2.5'>
                  <p className='text-[10px] uppercase font-bold text-muted-foreground'>
                    Tom da voz
                  </p>
                  <p className='mt-1 font-semibold text-foreground leading-snug'>
                    {selected.tom_da_voz}
                  </p>
                </div>
              </div>
              <div className='flex items-center gap-2 rounded-lg border border-border/70 bg-muted/30 p-2.5'>
                <span
                  className='size-5 rounded-md border border-border shrink-0'
                  style={{ backgroundColor: selected.cor_da_legenda }}
                  aria-hidden='true'
                />
                <span className='text-muted-foreground'>Cor da legenda</span>
                <code className='font-mono font-semibold text-foreground'>
                  {selected.cor_da_legenda}
                </code>
              </div>
            </div>
          )}

          <DialogFooter className='border-t border-border/60 pt-3'>
            <Button
              variant='outline'
              size='sm'
              onClick={() => setConfirmOpen(false)}
              disabled={triggering}
              className='text-xs h-8 font-medium'
            >
              Cancelar
            </Button>
            <Button
              size='sm'
              onClick={() => void handleConfirmTrigger()}
              disabled={triggering}
              className='gap-1.5 text-xs h-8 font-medium bg-slate-900 hover:bg-slate-800 text-white dark:bg-slate-100 dark:text-slate-900 dark:hover:bg-white shadow-xs'
            >
              {triggering ? (
                <>
                  <Loader2 className='size-3.5 animate-spin' />
                  Disparando…
                </>
              ) : (
                <>
                  <Play className='size-3.5' />
                  Confirmar disparo
                </>
              )}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      {/* Formulário criar/editar nicho (M4) */}
      <NicheFormDialog
        key={`${formNonce}-${formNiche?.id ?? 'new'}`}
        open={formOpen}
        onOpenChange={setFormOpen}
        niche={formNiche}
        onSaved={() => void loadData()}
      />

      {/* Confirmação de exclusão de nicho (M4) */}
      <ConfirmDialog
        open={deleteTarget !== null}
        onOpenChange={(open) => {
          if (!open) setDeleteTarget(null)
        }}
        title={`Excluir o nicho ${deleteTarget?.display_name ?? ''}?`}
        desc='O nicho some da lista. Nichos do YAML padrão não podem ser excluídos por aqui — só os criados na tela.'
        confirmText={deleting ? 'Excluindo…' : 'Excluir nicho'}
        destructive
        handleConfirm={() => void handleConfirmDelete()}
      />
    </>
  )
}
