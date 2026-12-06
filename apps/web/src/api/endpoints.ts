import { api, type Schemas } from "./client";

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
};
