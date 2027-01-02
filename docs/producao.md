# Colocar em produção

Como instalar o sistema em uma VPS com Docker, acesso só pelo Tailscale e backup diário fora do servidor. Os arquivos ficam em [`deploy/`](../deploy/).

- **Acesso:** nenhuma porta é aberta na internet. Só os aparelhos da sua rede Tailscale chegam à API, por HTTPS.
- **Serviços:** MongoDB, RabbitMQ e MinIO ficam em uma rede interna, com senha e sem saída para a internet.
- **Backup:** uma vez por dia, criptografado, com o banco e os documentos originais.

> **A API não tem login.** Quem está na sua rede Tailscale entra como `OWNER` e vê tudo. Só convide quem pode ver os documentos, ou restrinja o acesso nas regras do Tailscale. Nunca use o Funnel nem publique a porta 3000.

## Do que você precisa

- **VPS** com Linux, Docker e o plugin Compose. Recomendado: 4 vCPU, 8 GB de RAM e 80 GB de disco.
- **Conta no Tailscale**, com o aplicativo no seu computador.
- **Espaço para o backup fora da VPS:** qualquer destino que o [restic](https://restic.readthedocs.io/en/stable/030_preparing_a_new_repo.html) aceite, como um bucket compatível com S3. De preferência, em outra empresa.

## Instalar

### 1. Preparar o Tailscale

No [painel do Tailscale](https://login.tailscale.com/admin):

1. Em **DNS**, ligue **MagicDNS** e **HTTPS Certificates**. O nome da máquina vai para um registro público de certificados: não use nome de cliente nele.
2. Em **Access controls**, crie a tag `tag:server`. Um servidor com tag não precisa entrar de novo a cada 180 dias.
3. Em **Settings > Keys**, gere uma chave de autenticação com essa tag, sem marcar **Reusable** nem **Ephemeral**.

### 2. Baixar e configurar

Na VPS:

```bash
git clone https://github.com/eedumarquess/document-parser.git
cd document-parser/deploy
cp .env.example .env
chmod 600 .env
for name in MONGO_ROOT_PASSWORD MONGO_APP_PASSWORD RABBITMQ_PASSWORD MINIO_PASSWORD RESTIC_PASSWORD; do
  sed -i "s/^$name=$/$name=$(openssl rand -hex 24)/" .env
done
nano .env
```

O laço preenche as senhas. No editor, complete `TS_AUTHKEY`, `RESTIC_REPOSITORY` e as credenciais do bucket.

**Copie a `RESTIC_PASSWORD` para o seu gerenciador de senhas agora.** Se a VPS se perder e essa senha só existir nela, o backup não abre.

### 3. Ligar

```bash
docker compose up -d --build --wait
docker compose exec tailscale tailscale serve status
```

O segundo comando mostra o endereço, como `https://document-parser.sua-rede.ts.net`. Abra-o em um aparelho da sua rede Tailscale: é a tela de uso. As rotas da API ficam em `/docs`. O primeiro acesso demora alguns segundos, por causa do certificado.

### 4. Fazer o primeiro backup

```bash
docker compose exec backup backup now
docker compose exec backup backup list
```

Não deixe para depois: é aqui que aparece uma credencial errada.

### 5. Fechar o servidor

- No firewall do provedor, deixe entrar só o SSH (porta 22). O Tailscale não precisa de porta aberta.
- Use SSH com chave e desligue a entrada por senha.
- Ligue as atualizações automáticas de segurança do sistema.

## Dia a dia

Rode tudo dentro de `deploy/`.

| Quero | Comando |
| --- | --- |
| Ver se está tudo bem | `docker compose ps` |
| Ver os erros | `docker compose logs --tail 100 worker` |
| Atualizar | `docker compose exec backup backup now`, depois `git pull` e `docker compose up -d --build --wait` |
| Ver os backups | `docker compose exec backup backup list` |

O serviço `backup` aparece como `unhealthy` quando o último backup bom tem mais de 26 horas. **Ninguém é avisado sozinho:** olhe o `docker compose ps` de vez em quando.

## Backup

Todo dia às 03:30 (`BACKUP_TIME`). Se falhar, tenta de novo a cada 30 minutos. Ficam os 7 últimos dias e as 4 últimas semanas (`BACKUP_KEEP_DAILY` e `BACKUP_KEEP_WEEKLY`).

| O quê | No backup? |
| --- | --- |
| Templates, jobs, resultados e auditoria | Sim |
| Documentos originais | Sim |
| Imagens das dúvidas | Não. Elas precisam sumir em 30 dias, e o backup as guardaria por mais tempo |
| Fila de processamento | Não. Depois de restaurar, envie de novo o que estava sendo lido |
| `deploy/.env` | Não. Guarde a `RESTIC_PASSWORD` e as credenciais do bucket em outro lugar |

Um documento enviado no instante do backup pode ficar incompleto nele. Se isso acontecer, envie-o de novo.

## Prazo dos documentos originais

O worker apaga cada original 30 dias depois do último envio. O resultado continua disponível até completar 90 dias.

- **Guarde o documento oficial em outro lugar.** Prontuário tem prazo legal de guarda próprio, bem maior que 30 dias, e este sistema não deve ser a única cópia.
- **Nos backups, uma cópia ainda vive por até cerca de 4 semanas** depois que o arquivo é apagado.
- **Restaurar um backup traz de volta originais já vencidos**, até a próxima limpeza, que roda quando o worker inicia e a cada hora.
- **Ao atualizar de uma versão que não apagava**, os originais vencidos são apagados assim que o worker sobe.

## Restaurar

**Em um servidor novo:** faça os passos 1 e 2 da instalação, com a **mesma** `RESTIC_PASSWORD` e o mesmo `RESTIC_REPOSITORY`. As outras senhas podem ser novas. Antes de ligar:

```bash
docker compose run --rm --build restore
docker compose up -d --build --wait
```

**No mesmo servidor**, para voltar no tempo. Os dados atuais são apagados:

```bash
docker compose exec backup backup now
docker compose stop tailscale api worker minio
docker compose run --rm restore restore ID --replace
docker compose up -d --wait
```

Troque `ID` pelo código que aparece em `backup list`. Sem `--replace`, o comando se recusa a mexer em dados que já existem.

Teste uma restauração de vez em quando, em outra máquina. Backup que nunca foi restaurado não é garantia.

## Limites

- **Uma máquina só:** se a VPS cair, o sistema fica fora até ela voltar ou até você restaurar em outra.
- **Dados de pacientes reais:** resolva o acesso sem login antes de usar dados reais. Veja também o prazo dos originais, abaixo.
- **Trocar uma senha:** mudar o `.env` depois do primeiro início não muda a senha que já está no MongoDB e no RabbitMQ.
- **Modelos no Ollama:** não estão incluídos. Uma VPS comum não tem placa de vídeo.
