# Latest Amazon Linux 2023 AMI for arm64 (t4g is Graviton-based).
data "aws_ssm_parameter" "al2023_arm64" {
  name = "/aws/service/ami-amazon-linux-latest/al2023-ami-kernel-default-arm64"
}

resource "aws_instance" "dev_server" {
  ami           = data.aws_ssm_parameter.al2023_arm64.value
  instance_type = var.instance_type
  subnet_id     = aws_subnet.public.id

  vpc_security_group_ids = [aws_security_group.dev_server.id]
  iam_instance_profile   = aws_iam_instance_profile.dev_server.name

  # Auto-assigned public IP, not an EIP. The subnet already sets
  # map_public_ip_on_launch, but keep it explicit here: without a NAT gateway
  # this address is the instance's only way out (dnf, ECR, SSM). Nothing
  # connects in on it; inbound traffic comes through CloudFront
  # (cloudfront.tf), which uses the private IP. The address is released on
  # every stop, so a stop/start or a hibernate/resume hands out a different
  # one, and that no longer matters.
  associate_public_ip_address = true

  # No SSH key pair is attached to this instance; access is via SSM Session Manager.
  key_name = null

  # Hibernation can only be requested at launch, so flipping this replaces the
  # instance. It needs an encrypted root volume with room for a RAM image on
  # top of the filesystem, which root_block_device below provides: 16 GiB of
  # encrypted gp3 against the 2 GiB of RAM on a t4g.small.
  hibernation = var.hibernation_enabled

  root_block_device {
    volume_type           = "gp3"
    volume_size           = var.root_volume_size
    encrypted             = true
    delete_on_termination = true

    tags = {
      Name = "${var.project}-${var.stage}-server-root"
    }
  }

  user_data = file("${path.module}/user_data.sh")

  metadata_options {
    http_tokens   = "required"
    http_endpoint = "enabled"

    # IMDSv2 token responses must survive one extra hop to reach containers
    # on Docker's bridge network that take the instance role's credentials.
    # The AL2023 AMI already defaults to 2; this keeps it from depending on
    # the AMI.
    http_put_response_hop_limit = 2
  }

  tags = {
    Name = "${var.project}-${var.stage}-server"
  }

  lifecycle {
    # Both arguments force replacement, which deletes the root volume.
    # - ami: the data source above returns a newer image whenever one is
    #   published. To upgrade, compare `terraform output ami_id` with the
    #   latest AMI, then run `terraform apply -replace=aws_instance.dev_server`,
    #   which replaces the instance unconditionally.
    # - associate_public_ip_address: a stopped or hibernated instance has
    #   released its public IP and reads back as false.
    ignore_changes = [ami, associate_public_ip_address]
  }
}

# Publishes the instance ID so it can be read without access to this
# configuration's state. It follows the instance when it is replaced.
resource "aws_ssm_parameter" "instance_id" {
  name        = "/${var.project}/${var.stage}/instance-id"
  description = "ID of the ${var.project}-${var.stage} server instance"
  type        = "String"
  value       = aws_instance.dev_server.id

  tags = {
    Name = "${var.project}-${var.stage}-instance-id"
  }
}
