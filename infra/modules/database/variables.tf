variable "name" {
  type = string
}
variable "prod" {
  type = bool
}
variable "protect" {
  type = bool
}
variable "network" {
  type = object({ db = list(string), app = list(string), groups = map(string) })
}
variable "release" {
  type = string
}
