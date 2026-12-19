variable "name" {
  type = string
}
variable "environment" {
  type = string
}
variable "prod" {
  type = bool
}
variable "protect" {
  type = bool
}
variable "network" {
  type = object({ public = list(string), app = list(string), groups = map(string), vpc_id = string })
}
variable "release" {
  type = string
}
variable "db_host" {
  type = string
}
variable "app_secret" {
  type = string
}
variable "region" {
  type = string
}
variable "certificate_arn" {
  type = string
}
variable "domain" {
  type = string
}
variable "zone_id" {
  type = string
}
variable "ami_id" {
  type = string
}
variable "minimum" {
  type = number
}
variable "maximum" {
  type = number
}
variable "target_requests" {
  type = number
}
