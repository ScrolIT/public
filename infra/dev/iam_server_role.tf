data "aws_iam_policy_document" "ec2_assume_role" {
  statement {
    effect  = "Allow"
    actions = ["sts:AssumeRole"]

    principals {
      type        = "Service"
      identifiers = ["ec2.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "dev_server" {
  name               = "${var.project}-${var.stage}-server-role"
  assume_role_policy = data.aws_iam_policy_document.ec2_assume_role.json

  tags = {
    Name = "${var.project}-${var.stage}-server-role"
  }
}

resource "aws_iam_role_policy_attachment" "ssm_core" {
  role       = aws_iam_role.dev_server.name
  policy_arn = "arn:aws:iam::aws:policy/AmazonSSMManagedInstanceCore"
}

resource "aws_iam_instance_profile" "dev_server" {
  name = "${var.project}-${var.stage}-server-profile"
  role = aws_iam_role.dev_server.name

  tags = {
    Name = "${var.project}-${var.stage}-server-profile"
  }
}

# Lets the dev server pull images from ECR (repository lives in bootstrap/ecr.tf).
resource "aws_iam_role_policy_attachment" "ecr_read_only" {
  role       = aws_iam_role.dev_server.name
  policy_arn = "arn:aws:iam::aws:policy/AmazonEC2ContainerRegistryReadOnly"
}
