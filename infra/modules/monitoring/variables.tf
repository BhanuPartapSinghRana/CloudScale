variable "name" {
  type = string
}
variable "environment" {
  type = string
}
variable "region" {
  type = string
}
variable "email" {
  type = string
}
variable "budget" {
  type = number
}
variable "db_id" {
  type = string
}
variable "fleet" {
  type = object({ alb = string, target = string, asg = string, minimum = number })
}
