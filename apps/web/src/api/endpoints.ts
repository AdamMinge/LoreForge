import { api, getIfChanged, type Schemas } from "./client";

const id = (value: string) => encodeURIComponent(value);

export type CampaignView = Schemas["GmCampaignView"] | Schemas["PlayerCampaignView"];
export type CharacterView = Schemas["GmCharacterView"] | Schemas["PlayerCharacterView"];

export const endpoints = {
  me: () => api<Schemas["MeResponse"]>("/me"),
  login: (body: Schemas["LoginRequest"]) =>
    api<Schemas["LoginResponse"]>("/auth/login", { method: "POST", body }),
  logout: () => api<void>("/auth/logout", { method: "POST" }),
  campaigns: () => api<Schemas["CampaignSummary"][]>("/campaigns"),
  createCampaign: (body: Schemas["CreateCampaignRequest"]) =>
    api<Schemas["GmCampaignView"]>("/campaigns", { method: "POST", body }),
  campaign: (campaignId: string) => api<CampaignView>(`/campaigns/${id(campaignId)}`),
  members: (campaignId: string) =>
    api<Schemas["MemberView"][]>(`/campaigns/${id(campaignId)}/members`),
  revokeMember: (campaignId: string, membershipId: string) =>
    api<Schemas["MemberView"]>(
      `/campaigns/${id(campaignId)}/members/${id(membershipId)}/revoke`,
      { method: "POST" },
    ),
  reinstateMember: (campaignId: string, membershipId: string) =>
    api<Schemas["MemberView"]>(
      `/campaigns/${id(campaignId)}/members/${id(membershipId)}/reinstate`,
      { method: "POST" },
    ),
  invitations: (campaignId: string) =>
    api<Schemas["InvitationView"][]>(`/campaigns/${id(campaignId)}/invitations`),
  revokeInvitation: (campaignId: string, invitationId: string) =>
    api<Schemas["InvitationView"]>(
      `/campaigns/${id(campaignId)}/invitations/${id(invitationId)}/revoke`,
      { method: "POST" },
    ),
  createInvitation: (campaignId: string, body: Schemas["CreateInvitationRequest"] = {}) =>
    api<Schemas["InvitationCreated"]>(`/campaigns/${id(campaignId)}/invitations`, {
      method: "POST",
      body,
    }),
  redeem: (body: Schemas["RedeemInvitationRequest"]) =>
    api<Schemas["RedeemInvitationResponse"]>("/invitations/redeem", { method: "POST", body }),
  characters: (campaignId: string) =>
    api<CharacterView[]>(`/campaigns/${id(campaignId)}/characters`),
  createCharacter: (campaignId: string, body: Schemas["CreateCharacterRequest"]) =>
    api<Schemas["GmCharacterView"]>(`/campaigns/${id(campaignId)}/characters`, {
      method: "POST",
      body,
    }),
  assignCharacter: (campaignId: string, characterId: string, accountId: string) =>
    api<Schemas["AssignmentView"]>(
      `/campaigns/${id(campaignId)}/characters/${id(characterId)}/assignments`,
      { method: "POST", body: { account_id: accountId } },
    ),
  lore: (campaignId: string) => api<Schemas["GmLoreEntryView"][]>(`/campaigns/${id(campaignId)}/lore`),
  createLore: (
    campaignId: string,
    body: Schemas["CreateLoreEntryRequest"],
    operationId?: string,
  ) =>
    api<Schemas["GmLoreEntryView"]>(`/campaigns/${id(campaignId)}/lore`, {
      method: "POST",
      body,
      operationId,
    }),
  updateLore: (
    campaignId: string,
    entryId: string,
    body: Schemas["UpdateLoreEntryRequest"],
    operationId?: string,
  ) =>
    api<Schemas["GmLoreEntryView"]>(`/campaigns/${id(campaignId)}/lore/${id(entryId)}`, {
      method: "PATCH",
      body,
      operationId,
    }),
  publications: (campaignId: string) =>
    api<Schemas["GmPublicationView"][]>(`/campaigns/${id(campaignId)}/publications`),
  previewPublication: (campaignId: string, body: Schemas["PublishRequest"]) =>
    api<Schemas["PreviewView"]>(`/campaigns/${id(campaignId)}/publications/preview`, {
      method: "POST",
      body,
    }),
  publish: (campaignId: string, body: Schemas["PublishRequest"]) =>
    api<Schemas["GmPublicationView"]>(`/campaigns/${id(campaignId)}/publications`, {
      method: "POST",
      body,
    }),
  republish: (campaignId: string, publicationId: string, body: Schemas["RepublishRequest"]) =>
    api<Schemas["GmPublicationView"]>(
      `/campaigns/${id(campaignId)}/publications/${id(publicationId)}/republish`,
      { method: "POST", body },
    ),
  unpublish: (campaignId: string, publicationId: string, expectedRevision: number) =>
    api<Schemas["GmPublicationView"]>(
      `/campaigns/${id(campaignId)}/publications/${id(publicationId)}/unpublish`,
      { method: "POST", body: { expected_revision: expectedRevision } },
    ),
  assets: (campaignId: string) =>
    api<Schemas["GmAssetView"][]>(`/campaigns/${id(campaignId)}/assets`),
  uploadAsset: (campaignId: string, label: string, file: File) =>
    api<Schemas["GmAssetView"]>(
      `/campaigns/${id(campaignId)}/assets?label=${encodeURIComponent(label)}`,
      { method: "POST", raw: { data: file, contentType: file.type || "application/octet-stream" } },
    ),
  feed: (campaignId: string, etag: string | null) =>
    getIfChanged<Schemas["FeedView"]>(`/campaigns/${id(campaignId)}/feed`, etag),
  rolls: (campaignId: string) => api<Schemas["RollView"][]>(`/campaigns/${id(campaignId)}/rolls`),
  roll: (campaignId: string, body: Schemas["RollRequest"]) =>
    api<Schemas["RollView"]>(`/campaigns/${id(campaignId)}/rolls`, { method: "POST", body }),
  reportRoll: (campaignId: string, body: Schemas["ManualRollRequest"]) =>
    api<Schemas["RollView"]>(`/campaigns/${id(campaignId)}/rolls/manual`, {
      method: "POST",
      body,
    }),
};

export const handoutAssetUrl = (campaignId: string, publicationId: string) =>
  `/api/v1/campaigns/${id(campaignId)}/handouts/${id(publicationId)}/asset`;
