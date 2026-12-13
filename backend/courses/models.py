import math
from decimal import Decimal

from django.db import models

from boats.models import RatingType


def haversine_nm(lat1, lon1, lat2, lon2) -> float:
    r_nm = 3440.065
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r_nm * math.asin(math.sqrt(a))


class Mark(models.Model):
    name = models.CharField(max_length=60, unique=True)
    lat = models.FloatField()
    lon = models.FloatField()
    # Where this mark is when the alternate start is used (a start, or anything laid from it). Blank: it does not move.
    alt_lat = models.FloatField(null=True, blank=True)
    alt_lon = models.FloatField(null=True, blank=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class Course(models.Model):
    name = models.CharField(max_length=80, unique=True)
    course_type = models.ForeignKey(RatingType, on_delete=models.PROTECT, related_name="courses")
    marks = models.ManyToManyField(Mark, through="CourseLeg")
    distance_override = models.DecimalField(max_digits=6, decimal_places=2, null=True, blank=True)
    description = models.CharField(max_length=300, blank=True, help_text="Route, e.g. Start (S) => Wes (P) => Finish")
    series = models.CharField(max_length=80, blank=True, help_text="Which course sheet it belongs to")

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name

    def _length(self, alternate: bool) -> Decimal:
        def position(mark):
            if alternate and mark.alt_lat is not None and mark.alt_lon is not None:
                return mark.alt_lat, mark.alt_lon
            return mark.lat, mark.lon

        points = [position(leg.mark) for leg in self.legs.select_related("mark").order_by("order")]
        return Decimal(str(round(sum(haversine_nm(*a, *b) for a, b in zip(points, points[1:])), 2)))

    @property
    def computed_distance_nm(self) -> Decimal:
        return self._length(alternate=False)

    @property
    def alt_distance_nm(self) -> Decimal | None:
        """The length from the alternate start, or None when no mark on the course moves with it."""
        if not self.marks.filter(alt_lat__isnull=False, alt_lon__isnull=False).exists():
            return None
        return self.distance_override if self.distance_override is not None else self._length(alternate=True)

    @property
    def distance_nm(self) -> Decimal:
        return self.distance_override if self.distance_override is not None else self.computed_distance_nm


class CourseLeg(models.Model):
    course = models.ForeignKey(Course, on_delete=models.CASCADE, related_name="legs")
    mark = models.ForeignKey(Mark, on_delete=models.PROTECT)
    order = models.PositiveIntegerField()

    class Meta:
        ordering = ["course", "order"]
        constraints = [models.UniqueConstraint(fields=["course", "order"], name="uniq_course_leg_order")]
