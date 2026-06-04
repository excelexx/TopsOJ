import re

def cmp(a,b):
       return (a<b)

def split_string_with_conversion(s):
       return [int(x) if x.isdigit() else x for x in re.findall(r'\d+|\D+', s)]

def natural_sort(a,b,index): #input string
       if index is not None:
              a=str(a[index])
              b=str(b[index])
       a_decompose=split_string_with_conversion(a)

       b_decompose=split_string_with_conversion(b)

       if isinstance(a_decompose[0], int):
              a_decompose.insert(0,"")
       if isinstance(b_decompose[0], int):
              b_decompose.insert(0,"")

       for i in range(min(len(a_decompose),len(b_decompose))):
              if a_decompose[i]!=b_decompose[i]:
                     return a_decompose[i]<b_decompose[i]

       return len(a_decompose)<len(b_decompose)
       
def quicksort(a,start,end,index=None,cmp=natural_sort):
       if start<end:
              x=a[int((start+end)/2)]
              j=end+1
              i=start-1
              while j>i:
                     j-=1
                     while cmp(x,a[j],index):
                            j-=1
                     i+=1
                     while cmp(a[i],x,index):
                            i+=1
                     if i<j:
                            c=a[j]
                            a[j]=a[i]
                            a[i]=c
              quicksort(a,start,j,index,cmp)
              quicksort(a,j+1,end,index,cmp)
def bubblesort(a,cmp=cmp):
       for i in range(len(a)-1):
              for j in range(len(a)-1):
                     if not cmp(a[j],a[j+1]):
                            c=a[j]
                            a[j]=a[j+1]
                            a[j+1]=c


if __name__=="__main__":
       a = ["file10a", "0file2", "f0file10b", "file1"]
       quicksort(a, 0, len(a) - 1, cmp=natural_sort)
       print(a)

       quicksort(a, 0, len(a) - 1, cmp=cmp)
       print(a)
